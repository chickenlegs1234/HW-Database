# -*- coding: utf-8 -*-
"""
ChickenLegs Bicycle Hardware Database (Portable Desktop GUI + CLI)  -  version 2.0

Tracks bike hardware components and wheel cassette changes in a single JSON file,
including manufacturer tracking, age alerts, lifespan correlation analysis,
colour coding and editable service intervals.

What's new in 2.0
  - Overview tab: ONE table for every component on every bike plus wheelset cassettes,
    with filters for bike/wheelset, component, brand, status and free-text search.
    Click a column heading to sort; double-click a row to log a change for it.
  - Service intervals (the old AGE_THRESHOLDS_DAYS) are editable on the Settings tab and
    are saved inside the database file.
  - Colour-coded tabs, bikes (row tint) and components (swatch), plus status colours.
  - Changes are saved automatically; Undo (Ctrl+Z); backups; safe file writing.
  - No console window behind the GUI. A console appears ONLY if the GUI cannot start
    (or when you pass --cli).

Portable Executable Notes:
  - Stores `HardwareLive.json` directly alongside the `.exe` (or `.py` script) by default,
    with an option to choose or switch database locations via the GUI.
  - Launches the Desktop GUI by default; pass `--cli` for the command-line interface.
  - Build with PyInstaller's windowed mode so no console is shown:
        pyinstaller --noconfirm --windowed --name BikeHardwareGUI BikeHardwareGUI.py
  - The JSON stays compatible with earlier versions: the file is still
    [bikes, wheels] with an optional third item holding the settings.
"""

import copy
import csv
import json
import logging
import os
import re
import shutil
import sys
import traceback
from datetime import datetime, date, timedelta

try:
    from tabulate import tabulate
except ImportError:
    tabulate = None

try:
    import tkinter as tk
    from tkinter import ttk, messagebox, simpledialog, filedialog, colorchooser
    HAS_TK = True
except ImportError:
    HAS_TK = False

# ANSI colour codes for terminal output (blanked out if the console cannot show them)
CRED = '\033[31;1m'
CGRE = '\033[32;1m'
CYEL = '\033[33;1m'
CMAG = '\033[36m'
CBRT = '\033[1m'
CEND = '\033[0m'

APP_TITLE = 'ChickenLegs Bike Hardware Maintenance Database'
APP_VERSION = '2.0'
DATA_FILENAME = 'HardwareLive.json'
CASSETTE = 'Cassette'

# Default components and recommended inspection thresholds (in days).
# These are the factory defaults; your own values are edited on the Settings tab
# and stored in the database file.
DEFAULT_HARDWARE = ['Headset', 'BottomBracket', 'Chainset', 'Chain', 'Cables']
AGE_THRESHOLDS_DAYS = {
    'Chain': 180,
    'Cassette': 365,
    'Cables': 365,
    'BottomBracket': 540,
    'Headset': 730,
    'Chainset': 730,
}
DEFAULT_THRESHOLD_DAYS = 365
DEFAULT_DUE_SOON_PCT = 80      # "Due soon" starts when this % of the interval has elapsed
MAX_UNDO = 25
BACKUPS_TO_KEEP = 5

# Colours -------------------------------------------------------------------
BIKE_PALETTE = ['#2F80ED', '#EB5757', '#27AE60', '#F2994A', '#9B51E0', '#00A6A6', '#B5651D', '#56616B']
WHEEL_PALETTE = ['#6D4C41', '#AD1457', '#00838F', '#7CB342', '#5E35B1', '#F9A825']
COMPONENT_PALETTE = ['#8D99AE', '#BC6C25', '#588157', '#E76F51', '#3D5A80', '#B56576', '#6D597A', '#99582A']
DEFAULT_COMPONENT_COLOURS = {
    'Chain': '#D1495B',
    'Cassette': '#EDAE49',
    'Cables': '#00798C',
    'BottomBracket': '#30638E',
    'Headset': '#6A4C93',
    'Chainset': '#2A9D8F',
}
PALETTES = {'bikes': BIKE_PALETTE, 'wheels': WHEEL_PALETTE, 'components': COMPONENT_PALETTE}

APP_BG = '#F4F6F8'
UI_FONT = ('Segoe UI', 10)
UI_FONT_BOLD = ('Segoe UI', 10, 'bold')
TAB_COLOURS = {
    'overview': '#2F80ED',
    'record': '#27AE60',
    'analysis': '#9B51E0',
    'manage': '#F2994A',
    'settings': '#56616B',
}

STATUS_LABELS = {'overdue': 'Overdue', 'soon': 'Due soon', 'ok': 'OK', 'none': 'Not recorded'}
STATUS_RANK = {'overdue': 0, 'soon': 1, 'ok': 2, 'none': 3}
ALL = 'All'


def get_app_directory():
    """
    Returns the folder containing the running executable (when frozen with PyInstaller)
    or the folder containing this .py file during normal Python execution.
    """
    if getattr(sys, 'frozen', False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


DATA_DIR = get_app_directory()
DATA_FILE = os.path.join(DATA_DIR, DATA_FILENAME)
LOG_PATH = None


def get_support_dir():
    """A per-user folder that is always writable (used for the log file and backups)."""
    base = os.environ.get('LOCALAPPDATA') or os.path.join(os.path.expanduser('~'), '.local', 'share')
    return os.path.join(base, 'BikeHardwareDatabase')


def setup_logging():
    """Logs errors to a file so problems can be diagnosed even without a console."""
    global LOG_PATH
    try:
        folder = get_support_dir()
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, 'BikeHardware.log')
        logging.basicConfig(
            filename=path, level=logging.INFO, encoding='utf-8',
            format='%(asctime)s %(levelname)s %(message)s'
        )
        LOG_PATH = path
    except OSError:
        LOG_PATH = None


# ---------------------------------------------------------------------------
# Colour helpers
# ---------------------------------------------------------------------------

def _rgb(hex_colour):
    h = hex_colour.lstrip('#')
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def tint(hex_colour, amount):
    """Mix a colour with white. amount=0 -> original, amount=1 -> white."""
    r, g, b = _rgb(hex_colour)
    return '#%02x%02x%02x' % tuple(int(c + (255 - c) * amount) for c in (r, g, b))


def text_on(hex_colour):
    """Black or white text, whichever is readable on the given background."""
    r, g, b = _rgb(hex_colour)
    return '#000000' if (0.299 * r + 0.587 * g + 0.114 * b) > 150 else '#FFFFFF'


# ---------------------------------------------------------------------------
# Settings (service intervals + colours) - stored as the optional 3rd item in the JSON
# ---------------------------------------------------------------------------

def default_settings():
    return {
        'thresholds': dict(AGE_THRESHOLDS_DAYS),
        'default_threshold': DEFAULT_THRESHOLD_DAYS,
        'due_soon_pct': DEFAULT_DUE_SOON_PCT,
        'colours': {'bikes': {}, 'wheels': {}, 'components': {}},
    }


def _valid_days(value):
    return isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 5000


def _valid_colour(value):
    return isinstance(value, str) and re.fullmatch(r'#[0-9a-fA-F]{6}', value) is not None


def normalise_settings(raw):
    """Merges stored settings over the defaults, ignoring anything malformed."""
    settings = default_settings()
    if not isinstance(raw, dict):
        return settings
    thresholds = raw.get('thresholds')
    if isinstance(thresholds, dict):
        for name, days in thresholds.items():
            if isinstance(name, str) and _valid_days(days):
                settings['thresholds'][name] = days
    if _valid_days(raw.get('default_threshold')):
        settings['default_threshold'] = raw['default_threshold']
    pct = raw.get('due_soon_pct')
    if isinstance(pct, int) and not isinstance(pct, bool) and 50 <= pct <= 100:
        settings['due_soon_pct'] = pct
    colours = raw.get('colours')
    if isinstance(colours, dict):
        for group in ('bikes', 'wheels', 'components'):
            stored = colours.get(group)
            if isinstance(stored, dict):
                for name, colour in stored.items():
                    if _valid_colour(colour):
                        settings['colours'][group][str(name)] = colour
    return settings


def threshold_for(part, settings):
    return settings['thresholds'].get(part, settings['default_threshold'])


def colour_for(settings, group, name):
    """Returns the stored colour for a bike / wheelset / component, assigning a stable one on first use."""
    store = settings['colours'][group]
    if name not in store:
        if group == 'components' and name in DEFAULT_COMPONENT_COLOURS:
            store[name] = DEFAULT_COMPONENT_COLOURS[name]
        else:
            palette = PALETTES[group]
            used = set(store.values())
            if group == 'components':
                used |= set(DEFAULT_COMPONENT_COLOURS.values())
            free = [c for c in palette if c not in used]
            store[name] = free[0] if free else palette[len(store) % len(palette)]
    return store[name]


# ---------------------------------------------------------------------------
# Core Data, Validation & Analysis Logic (Shared by CLI & GUI)
# ---------------------------------------------------------------------------

def today_dt():
    return datetime.combine(date.today(), datetime.min.time())


def parse_date(date_str):
    """Parses a dd/mm/yyyy string into a datetime object. Returns None if invalid."""
    if not isinstance(date_str, str):
        return None
    clean = date_str.strip().replace('-', '/')
    if not re.match(r'^(0?[1-9]|[12][0-9]|3[01])/(0?[1-9]|1[012])/\d{4}$', clean):
        return None
    try:
        return datetime.strptime(clean, '%d/%m/%Y')
    except ValueError:
        return None


def format_history(entries):
    """Formats a list of {'date': ..., 'brand': ...} dicts for display."""
    if not entries:
        return 'No records'
    formatted = []
    for entry in entries:
        brand = entry.get('brand', 'Unknown')
        if brand and brand.lower() != 'unknown':
            formatted.append(f"{entry['date']} ({brand})")
        else:
            formatted.append(entry['date'])
    return ', '.join(formatted)


def is_newer_or_equal_date(new_date_str, history_list):
    """Validates that new_date_str is not older than the most recent recorded entry."""
    if not history_list:
        return True
    new_dt = parse_date(new_date_str)
    last_dt = parse_date(history_list[-1]['date'])
    return bool(new_dt and last_dt and new_dt >= last_dt)


def migrate_legacy_entries(entries):
    """Converts legacy string-only date lists into {'date', 'brand'} dicts."""
    migrated = []
    for item in entries:
        if isinstance(item, str):
            parsed = parse_date(item)
            norm_date = parsed.strftime('%d/%m/%Y') if parsed else item
            migrated.append({'date': norm_date, 'brand': 'Unknown'})
        elif isinstance(item, dict) and 'date' in item:
            migrated.append({
                'date': str(item['date']),
                'brand': str(item.get('brand') or 'Unknown')
            })
    return migrated


class DatabaseError(Exception):
    """The database file exists but cannot be understood."""


def load_database_file(filepath):
    """
    Loads the JSON database.
    Returns (bike, wheel, settings), or (None, None, None) if the file does not exist.
    Raises DatabaseError if the file exists but is unreadable or not in the expected format.
    """
    if not os.path.exists(filepath):
        return None, None, None
    try:
        with open(filepath, 'r', encoding='utf-8-sig') as f:
            raw = json.load(f)
    except (OSError, ValueError) as exc:
        raise DatabaseError(f'The file could not be read:\n{filepath}\n\n{exc}')
    if not (isinstance(raw, list) and len(raw) >= 2 and isinstance(raw[0], dict) and isinstance(raw[1], dict)):
        raise DatabaseError(f'The file is not in the expected format:\n{filepath}')
    try:
        bike = {
            str(b_name): {str(part): migrate_legacy_entries(entries) for part, entries in parts.items()}
            for b_name, parts in raw[0].items()
        }
        wheel = {str(w_name): migrate_legacy_entries(entries) for w_name, entries in raw[1].items()}
    except (AttributeError, TypeError) as exc:
        raise DatabaseError(f'The file contains unexpected data:\n{filepath}\n\n{exc}')
    settings = normalise_settings(raw[2] if len(raw) > 2 else None)
    return bike, wheel, settings


def save_database(filepath, bike, wheel, settings=None):
    """
    Writes the database safely: data goes to a temporary file first and then replaces the real
    file, so a crash mid-save cannot leave a half-written database. If the folder is read-only
    (e.g. C:\\Program Files, where only the JSON file itself was made writable by the installer)
    it falls back to writing the file in place.
    """
    payload = [bike, wheel]
    if settings is not None:
        payload.append(settings)
    tmp_path = filepath + '.tmp'
    try:
        with open(tmp_path, 'w', encoding='utf-8') as f:
            json.dump(payload, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, filepath)
        return
    except OSError:
        try:
            os.remove(tmp_path)
        except OSError:
            pass
    with open(filepath, 'w', encoding='utf-8') as f:
        json.dump(payload, f, indent=2)


def backup_database(filepath):
    """Copies the database into <user data>\\Backups, keeping the newest few. Returns the path or None."""
    try:
        if not os.path.exists(filepath):
            return None
        folder = os.path.join(get_support_dir(), 'Backups')
        os.makedirs(folder, exist_ok=True)
        stem = os.path.splitext(os.path.basename(filepath))[0]
        target = os.path.join(folder, f'{stem}_{datetime.now():%Y%m%d_%H%M%S}.json')
        shutil.copy2(filepath, target)
        old = sorted(n for n in os.listdir(folder) if n.startswith(stem + '_') and n.endswith('.json'))
        for name in old[:-BACKUPS_TO_KEEP]:
            try:
                os.remove(os.path.join(folder, name))
            except OSError:
                pass
        return target
    except OSError:
        logging.exception('Backup failed')
        return None


def create_dummy_data():
    """Generates realistic multi-brand sample data for testing and analysis."""
    bike = {
        'Canyon Endurace': {
            'Headset': [{'date': '10/01/2024', 'brand': 'Acros'}],
            'BottomBracket': [
                {'date': '10/01/2024', 'brand': 'Shimano'},
                {'date': '15/02/2025', 'brand': 'Wheels Mfg'}
            ],
            'Chainset': [{'date': '10/01/2024', 'brand': 'Shimano'}],
            'Chain': [
                {'date': '10/01/2024', 'brand': 'Shimano'},
                {'date': '20/05/2024', 'brand': 'Shimano'},
                {'date': '05/11/2024', 'brand': 'KMC'},
                {'date': '12/06/2025', 'brand': 'KMC'}
            ],
            'Cables': [
                {'date': '10/01/2024', 'brand': 'Shimano'},
                {'date': '18/01/2025', 'brand': 'Jagwire'}
            ]
        },
        'Specialized Crux': {
            'Headset': [{'date': '01/03/2024', 'brand': 'FSA'}],
            'BottomBracket': [{'date': '01/03/2024', 'brand': 'SRAM'}],
            'Chainset': [{'date': '01/03/2024', 'brand': 'SRAM'}],
            'Chain': [
                {'date': '01/03/2024', 'brand': 'SRAM'},
                {'date': '15/07/2024', 'brand': 'SRAM'},
                {'date': '10/01/2025', 'brand': 'YBN'}
            ],
            'Cables': [{'date': '01/03/2024', 'brand': 'Jagwire'}]
        }
    }
    wheel = {
        'DT Swiss PR1600': [
            {'date': '10/01/2024', 'brand': 'Shimano'},
            {'date': '05/11/2024', 'brand': 'Shimano'}
        ],
        'Zipp 303 Firecrest': [
            {'date': '01/03/2024', 'brand': 'SRAM'},
            {'date': '10/01/2025', 'brand': 'SRAM'}
        ]
    }
    return bike, wheel


def classify_age(age_days, threshold, due_soon_pct):
    """Returns 'overdue', 'soon', 'ok' or 'none' (no valid date recorded)."""
    if age_days is None:
        return 'none'
    if age_days >= threshold:
        return 'overdue'
    if age_days >= threshold * due_soon_pct / 100.0:
        return 'soon'
    return 'ok'


def get_inventory(bike, wheel, settings, today=None):
    """
    One flat list describing every tracked item (each bike component and each wheelset cassette):
    owner, component, last fitted date/brand, age in days, service interval and status.
    Used by the Overview tab, the alerts banner, CSV export and the CLI.
    """
    today = today or today_dt()
    rows = []

    def make_row(kind, owner, part, entries):
        last = entries[-1] if entries else None
        last_dt = parse_date(last['date']) if last else None
        threshold = threshold_for(part, settings)
        age = (today - last_dt).days if last_dt else None
        return {
            'kind': kind,
            'owner': owner,
            'part': part,
            'last_date': last['date'] if last else '',
            'last_dt': last_dt,
            'brand': last.get('brand', 'Unknown') if last else '',
            'age': age,
            'threshold': threshold,
            'status': classify_age(age, threshold, settings['due_soon_pct']),
            'history': format_history(entries),
            'count': len(entries),
        }

    for b_name, parts in bike.items():
        for part_name, entries in parts.items():
            rows.append(make_row('Bike', b_name, part_name, entries))
    for w_name, entries in wheel.items():
        rows.append(make_row('Wheelset', w_name, CASSETTE, entries))
    return rows


def status_text(row):
    status, age, threshold = row['status'], row['age'], row['threshold']
    if status == 'overdue':
        return f'OVERDUE by {age - threshold} d'
    if status == 'soon':
        return f'Due in {threshold - age} d'
    if status == 'ok':
        return f'OK ({threshold - age} d left)'
    return 'No record'


def get_age_alerts(bike, wheel, settings=None):
    """Returns a list of overdue component alert strings across all bikes and wheels."""
    settings = settings or default_settings()
    alerts = []
    for row in get_inventory(bike, wheel, settings):
        if row['status'] != 'overdue':
            continue
        if row['kind'] == 'Wheelset':
            alerts.append(
                f"Wheel '{row['owner']}' cassette ({row['brand']}) "
                f"is {row['age']} days old (threshold: {row['threshold']}d)"
            )
        else:
            alerts.append(
                f"{row['owner']} -> {row['part']} ({row['brand']}) "
                f"is {row['age']} days old (threshold: {row['threshold']}d)"
            )
    return alerts


def get_default_hardware_keys(bike):
    """All component names used by existing bikes (in order), or the defaults if there are none."""
    keys = []
    for parts in bike.values():
        for name in parts:
            if name not in keys:
                keys.append(name)
    return keys or list(DEFAULT_HARDWARE)


def compute_analysis_tables(bike, wheel):
    """
    Computes overall replacement rate rows and manufacturer correlation rows.
    Returns (overall_rows, brand_rows).
    """
    records_by_part = {}

    def collect_intervals(part_label, entries):
        if not entries:
            return
        parsed = []
        for e in entries:
            dt = parse_date(e['date'])
            if dt:
                parsed.append((dt, e.get('brand', 'Unknown')))
        parsed.sort(key=lambda x: x[0])

        if len(parsed) < 2:
            return

        records_by_part.setdefault(part_label, [])
        for i in range(1, len(parsed)):
            days_used = (parsed[i][0] - parsed[i - 1][0]).days
            worn_out_brand = parsed[i - 1][1]
            if days_used > 0:
                records_by_part[part_label].append({
                    'brand': worn_out_brand,
                    'days': days_used
                })

    for parts in bike.values():
        for part_name, entries in parts.items():
            collect_intervals(part_name, entries)

    for entries in wheel.values():
        collect_intervals('Cassette (Wheels)', entries)

    overall_rows = []
    brand_rows = []

    for part, intervals in sorted(records_by_part.items()):
        if not intervals:
            continue
        days_list = [x['days'] for x in intervals]
        avg_days = sum(days_list) / len(days_list)
        changes_per_year = 365.0 / avg_days if avg_days > 0 else 0
        overall_rows.append([
            part,
            len(days_list),
            f'{avg_days:.1f} days',
            f'{min(days_list)} - {max(days_list)} days',
            f'{changes_per_year:.2f} / yr'
        ])

        by_brand = {}
        for item in intervals:
            b = item['brand'] or 'Unknown'
            by_brand.setdefault(b, []).append(item['days'])

        sorted_brands = sorted(by_brand.items(), key=lambda kv: sum(kv[1]) / len(kv[1]), reverse=True)
        for brand, d_list in sorted_brands:
            avg_b = sum(d_list) / len(d_list)
            rate_b = 365.0 / avg_b if avg_b > 0 else 0
            brand_rows.append([
                part,
                brand,
                len(d_list),
                f'{avg_b:.1f} days',
                f'{rate_b:.2f} / yr'
            ])

    return overall_rows, brand_rows


# ---------------------------------------------------------------------------
# Console handling: keep the console hidden unless the GUI cannot start
# ---------------------------------------------------------------------------

def _disable_colours():
    global CRED, CGRE, CYEL, CMAG, CBRT, CEND
    CRED = CGRE = CYEL = CMAG = CBRT = CEND = ''


def ensure_console():
    """
    In a windowed (no-console) build there is no terminal to print to. This opens one on demand,
    so the CLI is only ever visible when it is really needed. Returns True if a new console
    window was created (so the caller can pause before it closes).
    """
    if os.name != 'nt':
        return False
    if sys.stdout is not None and sys.stdin is not None:
        return False                      # already running in a terminal / IDE console
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        created = False
        if not kernel32.GetConsoleWindow():
            if not kernel32.AllocConsole():
                return False
            created = True
        kernel32.SetConsoleOutputCP(65001)    # so box-drawing characters display correctly
        sys.stdout = open('CONOUT$', 'w', encoding='utf-8', buffering=1)
        sys.stderr = sys.stdout
        sys.stdin = open('CONIN$', 'r', encoding='utf-8')
        # Turn on ANSI colour support for this console window
        kernel32.CreateFileW.restype = ctypes.c_void_p
        handle = kernel32.CreateFileW('CONOUT$', 0xC0000000, 3, None, 3, 0, None)
        enabled = False
        if handle and handle != ctypes.c_void_p(-1).value:
            mode = ctypes.c_ulong()
            if kernel32.GetConsoleMode(ctypes.c_void_p(handle), ctypes.byref(mode)):
                enabled = bool(kernel32.SetConsoleMode(ctypes.c_void_p(handle), mode.value | 0x0004))
            kernel32.CloseHandle(ctypes.c_void_p(handle))
        if not enabled:
            _disable_colours()
        return created
    except Exception:
        logging.exception('Could not open a console window')
        _disable_colours()
        return False


# ---------------------------------------------------------------------------
# Portable Tkinter Desktop GUI
# ---------------------------------------------------------------------------

class StartupAbort(Exception):
    """Raised to close the program quietly before the window opens (e.g. unreadable database)."""


if HAS_TK:

    def make_tree(parent, columns, show='headings', height=None, selectmode='browse'):
        """A Treeview with vertical + horizontal scrollbars. Returns (container_frame, tree)."""
        frame = ttk.Frame(parent)
        options = {'height': height} if height else {}
        tree = ttk.Treeview(frame, columns=columns, show=show, selectmode=selectmode, **options)
        vsb = ttk.Scrollbar(frame, orient='vertical', command=tree.yview)
        hsb = ttk.Scrollbar(frame, orient='horizontal', command=tree.xview)
        tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        tree.grid(row=0, column=0, sticky='nsew')
        vsb.grid(row=0, column=1, sticky='ns')
        hsb.grid(row=1, column=0, sticky='ew')
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)
        return frame, tree

    class ColourTabs(tk.Frame):
        """A tab strip where every tab has its own colour (ttk.Notebook cannot do this)."""

        def __init__(self, parent):
            super().__init__(parent, bg=APP_BG)
            self.bar = tk.Frame(self, bg=APP_BG)
            self.bar.pack(fill='x')
            self.band = tk.Frame(self, height=5, bg='#999999')
            self.band.pack(fill='x')
            self.body = tk.Frame(self, bg=APP_BG)
            self.body.pack(fill='both', expand=True)
            self.tabs = {}
            self.current = None
            self.on_change = None

        def add(self, key, title, colour):
            frame = ttk.Frame(self.body, padding=10)
            label = tk.Label(self.bar, text=title, font=UI_FONT_BOLD, padx=18, pady=8, cursor='hand2')
            label.pack(side='left', padx=(0, 3))
            label.bind('<Button-1>', lambda _e, k=key: self.select(k))
            self.tabs[key] = {'label': label, 'frame': frame, 'colour': colour}
            self._paint(key, selected=False)
            return frame

        def _paint(self, key, selected):
            tab = self.tabs[key]
            if selected:
                tab['label'].configure(bg=tab['colour'], fg=text_on(tab['colour']))
            else:
                light = tint(tab['colour'], 0.6)
                tab['label'].configure(bg=light, fg='#222222')

        def select(self, key):
            if key not in self.tabs:
                return
            if self.current and self.current != key:
                self.tabs[self.current]['frame'].pack_forget()
                self._paint(self.current, selected=False)
            self.current = key
            self.tabs[key]['frame'].pack(fill='both', expand=True)
            self._paint(key, selected=True)
            self.band.configure(bg=self.tabs[key]['colour'])
            if self.on_change:
                self.on_change(key)

    class EntryDialog(simpledialog.Dialog):
        """Small dialog for editing one history entry (date + brand)."""

        def __init__(self, parent, title, date_str, brand, brands):
            self._date_str = date_str
            self._brand = brand
            self._brands = brands
            self.result = None
            self._parsed = None
            super().__init__(parent, title)

        def body(self, master):
            ttk.Label(master, text='Date (dd/mm/yyyy):').grid(row=0, column=0, sticky='w', padx=6, pady=6)
            self.date_entry = ttk.Entry(master, width=16)
            self.date_entry.insert(0, self._date_str)
            self.date_entry.grid(row=0, column=1, padx=6, pady=6)
            ttk.Label(master, text='Brand:').grid(row=1, column=0, sticky='w', padx=6, pady=6)
            self.brand_combo = ttk.Combobox(master, values=self._brands, width=24)
            self.brand_combo.set(self._brand)
            self.brand_combo.grid(row=1, column=1, padx=6, pady=6)
            return self.date_entry

        def validate(self):
            self._parsed = parse_date(self.date_entry.get())
            if not self._parsed:
                messagebox.showerror('Invalid Date', 'Please enter a valid date in dd/mm/yyyy format.', parent=self)
                return False
            return True

        def apply(self):
            brand = self.brand_combo.get().strip() or 'Unknown'
            self.result = (self._parsed.strftime('%d/%m/%Y'), brand)

    class HardwareDatabaseGUI:
        """Tabbed desktop interface built with Python's standard tkinter library."""

        TAB_DEFS = [
            ('overview', 'Overview'),
            ('record', 'Log a Change'),
            ('analysis', 'Lifespan Analysis'),
            ('manage', 'Bikes & Parts'),
            ('settings', 'Settings'),
        ]

        def __init__(self, root, filepath):
            self.root = root
            self.filepath = filepath
            self.undo_stack = []
            self.swatches = {}
            self.sort_col, self.sort_rev = 'status', False
            self.dirty = False
            self.banner_filter = None
            self.ov_items = {}
            self.ov_rows_shown = []
            self.th_items = {}
            self.col_items = {}

            root.withdraw()                      # avoid showing a half-built window
            root.title(APP_TITLE)
            root.geometry('1150x740')
            root.minsize(960, 620)
            self._setup_style()
            self._load_initial()
            self._build_menu()
            self._build_ui()
            self._bind_keys()
            root.report_callback_exception = self._report_callback_exception
            root.protocol('WM_DELETE_WINDOW', self.on_close)
            self.refresh_all()
            self.tabs.select('overview')
            root.deiconify()

        # ----- start-up -----------------------------------------------------
        def _setup_style(self):
            style = ttk.Style(self.root)
            if 'clam' in style.theme_names():
                style.theme_use('clam')
            self.root.configure(bg=APP_BG)
            style.configure('.', font=UI_FONT, background=APP_BG)
            style.configure('TLabelframe', background=APP_BG)
            style.configure('TLabelframe.Label', background=APP_BG, font=UI_FONT_BOLD)
            style.configure('Treeview', rowheight=26, font=UI_FONT, background='white', fieldbackground='white')
            style.configure('Treeview.Heading', font=UI_FONT_BOLD, padding=6)
            style.map('Treeview', background=[('selected', '#1F5FA8')], foreground=[('selected', '#FFFFFF')])
            style.configure('Accent.TButton', font=UI_FONT_BOLD, background='#27AE60', foreground='white', padding=(14, 6))
            style.map('Accent.TButton', background=[('active', '#1E8449'), ('disabled', '#A9CCB8')])
            style.configure('Hint.TLabel', foreground='#555555')

        def _load_initial(self):
            try:
                bike, wheel, settings = load_database_file(self.filepath)
            except DatabaseError as exc:
                logging.error('Database load failed: %s', exc)
                messagebox.showerror(
                    'Cannot open database',
                    f'{exc}\n\nNothing has been changed or overwritten. '
                    f'Automatic backups are kept in:\n{os.path.join(get_support_dir(), "Backups")}'
                )
                raise StartupAbort()
            if bike is None:
                self.bike, self.wheel, self.settings = {}, {}, default_settings()
                self.run_first_time_dialog()
            else:
                self.bike, self.wheel, self.settings = bike, wheel, settings
                backup_database(self.filepath)

        def run_first_time_dialog(self):
            """Prompts new users to load sample data or configure custom hardware keys."""
            use_sample = messagebox.askyesno(
                'First-Run Setup',
                f'No existing database found at:\n{self.filepath}\n\n'
                'Would you like to load the sample test database (2 bikes, 2 wheelsets)?\n'
                'Select "No" to set up your own custom hardware list.'
            )
            if use_sample:
                self.bike, self.wheel = create_dummy_data()
            else:
                raw_keys = simpledialog.askstring(
                    'Custom Hardware Categories',
                    'Enter comma-separated hardware items to track per bike:',
                    initialvalue=', '.join(DEFAULT_HARDWARE),
                    parent=self.root
                )
                keys = [k.strip() for k in (raw_keys or '').split(',') if k.strip()] or list(DEFAULT_HARDWARE)
                self.bike, self.wheel = {}, {}
                first_bike = simpledialog.askstring('Add First Bike', 'Enter your first bike name (optional):', parent=self.root)
                if first_bike and first_bike.strip():
                    self.bike[first_bike.strip()] = {k: [] for k in keys}
                first_wheel = simpledialog.askstring('Add First Wheelset', 'Enter your first wheelset name (optional):', parent=self.root)
                if first_wheel and first_wheel.strip():
                    self.wheel[first_wheel.strip()] = []
            self.save()

        # ----- menu, keys, status ----------------------------------------------
        def _build_menu(self):
            menubar = tk.Menu(self.root)
            file_menu = tk.Menu(menubar, tearoff=0)
            file_menu.add_command(label='Open / Switch Database...', command=self.switch_database_file)
            file_menu.add_command(label='Save Now', accelerator='Ctrl+S', command=self.manual_save)
            file_menu.add_command(label='Back Up Now', command=self.manual_backup)
            file_menu.add_command(label='Export Overview to CSV...', command=self.export_csv)
            file_menu.add_separator()
            file_menu.add_command(label='Exit', command=self.on_close)
            menubar.add_cascade(label='File', menu=file_menu)

            self.edit_menu = tk.Menu(menubar, tearoff=0)
            self.edit_menu.add_command(label='Undo', accelerator='Ctrl+Z', command=self.undo, state='disabled')
            menubar.add_cascade(label='Edit', menu=self.edit_menu)

            view_menu = tk.Menu(menubar, tearoff=0)
            for n, (key, title) in enumerate(self.TAB_DEFS, 1):
                view_menu.add_command(label=title, accelerator=f'Ctrl+{n}', command=lambda k=key: self.tabs.select(k))
            view_menu.add_separator()
            view_menu.add_command(label='Refresh', accelerator='F5', command=self.refresh_all)
            menubar.add_cascade(label='View', menu=view_menu)

            help_menu = tk.Menu(menubar, tearoff=0)
            help_menu.add_command(label='Quick Guide', command=self.show_guide)
            help_menu.add_command(label='About', command=self.show_about)
            menubar.add_cascade(label='Help', menu=help_menu)
            self.root.configure(menu=menubar)

        def _bind_keys(self):
            self.root.bind('<Control-s>', lambda _e: self.manual_save())
            self.root.bind('<Control-z>', lambda _e: self.undo())
            self.root.bind('<F5>', lambda _e: self.refresh_all())
            self.root.bind('<Control-f>', lambda _e: self._focus_search())
            for n, (key, _title) in enumerate(self.TAB_DEFS, 1):
                self.root.bind(f'<Control-Key-{n}>', lambda _e, k=key: self.tabs.select(k))

        def _focus_search(self):
            self.tabs.select('overview')
            self.search_entry.focus_set()
            self.search_entry.select_range(0, tk.END)

        def set_status(self, message, error=False):
            if not hasattr(self, 'status_label'):
                return                       # UI not built yet (first-run dialog)
            self.status_var.set(message)
            self.status_label.configure(foreground='#B00020' if error else '#333333')

        # ----- layout --------------------------------------------------------------
        def _build_ui(self):
            header = ttk.Frame(self.root, padding=(12, 8))
            header.pack(fill='x')
            ttk.Label(header, text=APP_TITLE, font=('Segoe UI', 15, 'bold')).pack(side='left')
            ttk.Button(header, text='Open / Switch Database...', command=self.switch_database_file).pack(side='right')
            self.undo_button = ttk.Button(header, text='Undo', command=self.undo, state='disabled')
            self.undo_button.pack(side='right', padx=8)

            self.banner = tk.Label(self.root, text='', anchor='w', justify='left', padx=14, pady=8, font=UI_FONT_BOLD)
            self.banner.pack(fill='x', padx=12, pady=(0, 8))
            self.banner.bind('<Button-1>', lambda _e: self._banner_clicked())
            self.banner.bind('<Configure>', lambda e: self.banner.configure(wraplength=max(200, e.width - 28)))

            self.status_var = tk.StringVar(value='Ready')
            self.path_var = tk.StringVar(value=self.filepath)
            bottom = ttk.Frame(self.root, padding=(12, 3))
            bottom.pack(side='bottom', fill='x')
            self.status_label = ttk.Label(bottom, textvariable=self.status_var)
            self.status_label.pack(side='left')
            ttk.Label(bottom, textvariable=self.path_var, style='Hint.TLabel').pack(side='right')

            self.tabs = ColourTabs(self.root)
            self.tabs.pack(fill='both', expand=True, padx=12, pady=(0, 6))
            frames = {}
            for key, title in self.TAB_DEFS:
                frames[key] = self.tabs.add(key, title, TAB_COLOURS[key])
            self._build_overview(frames['overview'])
            self._build_record(frames['record'])
            self._build_analysis(frames['analysis'])
            self._build_manage(frames['manage'])
            self._build_settings(frames['settings'])
            self.tabs.on_change = self._on_tab_change

        def _on_tab_change(self, key):
            if key == 'record':
                self._update_record_form()
            elif key == 'manage':
                self._refresh_manage()

        # ----- Overview tab -----------------------------------------------------------
        def _build_overview(self, parent):
            flt = ttk.LabelFrame(parent, text='Filter the hardware list', padding=8)
            flt.pack(fill='x')

            self.f_search = tk.StringVar()
            self.f_kind = tk.StringVar(value=ALL)
            self.f_owner = tk.StringVar(value=ALL)
            self.f_part = tk.StringVar(value=ALL)
            self.f_brand = tk.StringVar(value=ALL)
            self.f_status = tk.StringVar(value=ALL)

            ttk.Label(flt, text='Search:').grid(row=0, column=0, sticky='w', padx=(0, 4), pady=3)
            self.search_entry = ttk.Entry(flt, textvariable=self.f_search, width=26)
            self.search_entry.grid(row=0, column=1, sticky='w', padx=(0, 14), pady=3)
            self.f_search.trace_add('write', lambda *_: self.refresh_overview())

            self.kind_combo = self._filter_combo(flt, 'Show:', self.f_kind, 0, 2, ['All', 'Bikes only', 'Wheelsets only'], 14)
            self.owner_combo = self._filter_combo(flt, 'Bike / wheelset:', self.f_owner, 0, 4, [ALL], 22)
            self.status_combo = self._filter_combo(flt, 'Status:', self.f_status, 0, 6,
                                                   [ALL, 'Overdue', 'Due soon', 'OK', 'Not recorded'], 13)
            self.part_combo = self._filter_combo(flt, 'Component:', self.f_part, 1, 0, [ALL], 18)
            self.brand_combo = self._filter_combo(flt, 'Current brand:', self.f_brand, 1, 2, [ALL], 14)
            ttk.Button(flt, text='Clear filters', command=self.clear_filters).grid(row=1, column=6, columnspan=2, sticky='w', pady=3)
            ttk.Label(flt, text='(search also looks through the full fitting history)', style='Hint.TLabel').grid(
                row=1, column=4, columnspan=2, sticky='w', pady=3)

            self.legend = ttk.Frame(parent)
            self.legend.pack(fill='x', pady=(8, 4))

            actions = ttk.Frame(parent)
            actions.pack(fill='x', pady=(0, 4))
            self.ov_count_var = tk.StringVar()
            ttk.Label(actions, textvariable=self.ov_count_var, font=UI_FONT_BOLD).pack(side='left')
            ttk.Button(actions, text='Export list to CSV...', command=self.export_csv).pack(side='right')
            ttk.Button(actions, text='Log a change for selected row', command=self.log_selected_row).pack(side='right', padx=8)
            ttk.Label(actions, text='Tip: double-click a row to log a change.', style='Hint.TLabel').pack(side='right', padx=8)

            cols = ('owner', 'last', 'brand', 'age', 'status', 'history')
            frame, self.ov_tree = make_tree(parent, cols, show='tree headings')
            frame.pack(fill='both', expand=True)
            self.ov_titles = {
                'part': 'Component', 'owner': 'Bike / Wheelset', 'last': 'Last fitted',
                'brand': 'Current brand', 'age': 'Age (days)', 'status': 'Status', 'history': 'Fitting history',
            }
            widths = {'part': 150, 'owner': 170, 'last': 100, 'brand': 120, 'age': 80, 'status': 140, 'history': 420}
            self.ov_tree.column('#0', width=widths['part'], minwidth=110, stretch=False)
            for col in cols:
                self.ov_tree.column(col, width=widths[col], minwidth=60, stretch=(col == 'history'),
                                    anchor='e' if col == 'age' else 'w')
            for col in ['part'] + list(cols):
                heading_id = '#0' if col == 'part' else col
                self.ov_tree.heading(heading_id, text=self.ov_titles[col], command=lambda c=col: self.sort_overview(c))
            self.ov_tree.tag_configure('st_overdue', foreground='#B00020', font=UI_FONT_BOLD)
            self.ov_tree.tag_configure('st_soon', foreground='#8A5A00')
            self.ov_tree.tag_configure('st_ok', foreground='#1B5E20')
            self.ov_tree.tag_configure('st_none', foreground='#777777')
            self.ov_tree.bind('<Double-1>', lambda _e: self.log_selected_row())
            self.ov_tree.bind('<Return>', lambda _e: self.log_selected_row())

        def _filter_combo(self, parent, label, var, row, col, values, width):
            ttk.Label(parent, text=label).grid(row=row, column=col, sticky='w', padx=(0, 4), pady=3)
            combo = ttk.Combobox(parent, textvariable=var, values=values, state='readonly', width=width)
            combo.grid(row=row, column=col + 1, sticky='w', padx=(0, 14), pady=3)
            combo.bind('<<ComboboxSelected>>', lambda _e: self.refresh_overview())
            return combo

        def clear_filters(self):
            self.f_search.set('')
            for var in (self.f_kind, self.f_owner, self.f_part, self.f_brand, self.f_status):
                var.set(ALL)
            self.refresh_overview()

        def swatch(self, colour):
            image = self.swatches.get(colour)
            if image is None:
                image = tk.PhotoImage(width=14, height=14)
                image.put('#777777', to=(0, 0, 14, 14))
                image.put(colour, to=(1, 1, 13, 13))
                self.swatches[colour] = image
            return image

        def components_in_use(self):
            names = []
            for parts in self.bike.values():
                for part in parts:
                    if part not in names:
                        names.append(part)
            if self.wheel and CASSETTE not in names:
                names.append(CASSETTE)
            return names

        def _ensure_colours(self):
            for name in self.bike:
                colour_for(self.settings, 'bikes', name)
            for name in self.wheel:
                colour_for(self.settings, 'wheels', name)
            for name in self.components_in_use():
                colour_for(self.settings, 'components', name)

        def owner_colour(self, row):
            return colour_for(self.settings, 'bikes' if row['kind'] == 'Bike' else 'wheels', row['owner'])

        def _set_options(self, combo, var, options):
            combo['values'] = options
            if var.get() not in options:
                var.set(options[0])

        def _rebuild_legend(self):
            for child in self.legend.winfo_children():
                child.destroy()

            def chips(row, title, items, group, var):
                ttk.Label(self.legend, text=title, style='Hint.TLabel', width=12).grid(row=row, column=0, sticky='w')
                holder = ttk.Frame(self.legend)
                holder.grid(row=row, column=1, sticky='w', pady=1)
                if not items:
                    ttk.Label(holder, text='none yet', style='Hint.TLabel').pack(side='left')
                for name in items:
                    colour = colour_for(self.settings, group, name)
                    active = (var.get() == name)
                    chip = tk.Label(
                        holder, text=name, bg=colour, fg=text_on(colour), padx=9, pady=2, cursor='hand2',
                        font=UI_FONT_BOLD if active else UI_FONT,
                        relief='sunken' if active else 'raised', bd=2 if active else 1
                    )
                    chip.pack(side='left', padx=(0, 5))
                    chip.bind('<Button-1>', lambda _e, n=name, v=var: self._chip_clicked(v, n))

            chips(0, 'Bikes:', list(self.bike), 'bikes', self.f_owner)
            chips(1, 'Wheelsets:', list(self.wheel), 'wheels', self.f_owner)
            chips(2, 'Components:', self.components_in_use(), 'components', self.f_part)
            ttk.Label(self.legend, text='Click a coloured label to filter on it; click again to clear.', style='Hint.TLabel').grid(
                row=3, column=1, sticky='w')

        def _chip_clicked(self, var, name):
            var.set(ALL if var.get() == name else name)
            self.refresh_overview()

        def refresh_overview(self):
            rows = get_inventory(self.bike, self.wheel, self.settings)
            self._ensure_colours()

            # keep the filter drop-downs in step with the data
            owners = [ALL] + list(self.bike) + [w for w in self.wheel if w not in self.bike]
            brands = sorted({r['brand'] for r in rows if r['brand']}, key=str.lower)
            self._set_options(self.owner_combo, self.f_owner, owners)
            self._set_options(self.part_combo, self.f_part, [ALL] + self.components_in_use())
            self._set_options(self.brand_combo, self.f_brand, [ALL] + brands)
            self._rebuild_legend()

            shown = [r for r in rows if self._passes_filters(r)]
            shown.sort(key=self._sort_key(self.sort_col), reverse=self.sort_rev)
            self.ov_rows_shown = shown

            tree = self.ov_tree
            tree.delete(*tree.get_children())
            self.ov_items = {}
            owner_tags = {}
            for n, r in enumerate(shown):
                key = (r['kind'], r['owner'])
                if key not in owner_tags:
                    tag = f'own{len(owner_tags)}'
                    owner_tags[key] = tag
                    tree.tag_configure(tag, background=tint(self.owner_colour(r), 0.82))
                part_colour = colour_for(self.settings, 'components', r['part'])
                owner_text = r['owner'] if r['kind'] == 'Bike' else f"{r['owner']}  (wheelset)"
                iid = tree.insert(
                    '', 'end', text=r['part'], image=self.swatch(part_colour),
                    values=(owner_text, r['last_date'] or '-', r['brand'] or '-',
                            '' if r['age'] is None else r['age'], status_text(r), r['history']),
                    tags=(owner_tags[key], 'st_' + r['status'])
                )
                self.ov_items[iid] = (r['kind'], r['owner'], r['part'])

            self._update_sort_headings()
            overdue = sum(1 for r in shown if r['status'] == 'overdue')
            soon = sum(1 for r in shown if r['status'] == 'soon')
            self.ov_count_var.set(f'Showing {len(shown)} of {len(rows)} items  -  {overdue} overdue, {soon} due soon')
            if not rows:
                self.ov_count_var.set('Nothing to show yet - add a bike or wheelset on the "Bikes & Parts" tab.')
            elif not shown:
                self.ov_count_var.set(f'No items match the current filters (0 of {len(rows)}). Use "Clear filters".')

        def _passes_filters(self, r):
            kind = self.f_kind.get()
            if kind == 'Bikes only' and r['kind'] != 'Bike':
                return False
            if kind == 'Wheelsets only' and r['kind'] != 'Wheelset':
                return False
            if self.f_owner.get() not in (ALL, r['owner']):
                return False
            if self.f_part.get() not in (ALL, r['part']):
                return False
            if self.f_brand.get() not in (ALL, r['brand']):
                return False
            wanted = self.f_status.get()
            if wanted != ALL and STATUS_LABELS[r['status']] != wanted:
                return False
            text = self.f_search.get().strip().lower()
            if text:
                haystack = f"{r['owner']} {r['part']} {r['brand']} {r['history']} {r['kind']}".lower()
                if not all(word in haystack for word in text.split()):
                    return False
            return True

        def _sort_key(self, col):
            def key(r):
                tail = (r['owner'].lower(), r['part'].lower())
                if col == 'part':
                    return (r['part'].lower(), r['owner'].lower())
                if col == 'owner':
                    return tail[0], tail[1]
                if col == 'last':
                    return (r['last_dt'] or datetime.min,) + tail
                if col == 'brand':
                    return (r['brand'].lower(),) + tail
                if col == 'age':
                    return (-1 if r['age'] is None else r['age'],) + tail
                if col == 'history':
                    return (r['history'].lower(),) + tail
                over = 0 if r['age'] is None else -(r['age'] - r['threshold'])
                return (STATUS_RANK[r['status']], over) + tail
            return key

        def sort_overview(self, col):
            if self.sort_col == col:
                self.sort_rev = not self.sort_rev
            else:
                self.sort_col, self.sort_rev = col, col in ('age', 'last')
            self.refresh_overview()

        def _update_sort_headings(self):
            for col, title in self.ov_titles.items():
                arrow = (' \u25BC' if self.sort_rev else ' \u25B2') if col == self.sort_col else ''
                self.ov_tree.heading('#0' if col == 'part' else col, text=title + arrow)

        def _banner_clicked(self):
            if self.banner_filter:
                self.clear_filters()
                self.f_status.set(self.banner_filter)
                self.sort_col, self.sort_rev = 'status', False
                self.tabs.select('overview')
                self.refresh_overview()

        def log_selected_row(self):
            selected = self.ov_tree.selection()
            if not selected:
                messagebox.showinfo('Select a row', 'Click a row in the list first, then choose "Log a change".')
                return
            kind, owner, part = self.ov_items[selected[0]]
            self.record_for(kind, owner, part)

        def export_csv(self):
            if not self.ov_rows_shown:
                messagebox.showinfo('Nothing to export', 'The list is empty (check your filters).')
                return
            path = filedialog.asksaveasfilename(
                title='Export current list to CSV', defaultextension='.csv',
                initialfile='BikeHardwareOverview.csv', filetypes=[('CSV (Excel)', '*.csv')]
            )
            if not path:
                return
            try:
                with open(path, 'w', newline='', encoding='utf-8-sig') as f:
                    writer = csv.writer(f)
                    writer.writerow(['Type', 'Bike / Wheelset', 'Component', 'Last fitted', 'Current brand',
                                     'Age (days)', 'Service interval (days)', 'Status', 'Fitting history'])
                    for r in self.ov_rows_shown:
                        writer.writerow([r['kind'], r['owner'], r['part'], r['last_date'], r['brand'],
                                         '' if r['age'] is None else r['age'], r['threshold'],
                                         STATUS_LABELS[r['status']], r['history']])
            except OSError as exc:
                messagebox.showerror('Export failed', f'Could not write the file:\n{exc}')
                return
            self.set_status(f'Exported {len(self.ov_rows_shown)} rows to {path}')

        # ----- Log a Change tab ------------------------------------------------------------
        def _build_record(self, parent):
            form = ttk.LabelFrame(parent, text='Log a hardware change', padding=12)
            form.pack(fill='x')

            self.rec_kind = tk.StringVar(value='Bike')
            self.rec_owner = tk.StringVar()
            self.rec_part = tk.StringVar()
            self.rec_date = tk.StringVar(value=datetime.now().strftime('%d/%m/%Y'))
            self.rec_brand = tk.StringVar()

            ttk.Label(form, text='What changed?').grid(row=0, column=0, sticky='w', padx=5, pady=5)
            kind_row = ttk.Frame(form)
            kind_row.grid(row=0, column=1, columnspan=4, sticky='w')
            ttk.Radiobutton(kind_row, text='A bike component', variable=self.rec_kind, value='Bike',
                            command=self._update_record_form).pack(side='left', padx=(0, 18))
            ttk.Radiobutton(kind_row, text='A wheelset cassette', variable=self.rec_kind, value='Wheelset',
                            command=self._update_record_form).pack(side='left')

            self.rec_owner_label = ttk.Label(form, text='Bike:')
            self.rec_owner_label.grid(row=1, column=0, sticky='w', padx=5, pady=5)
            self.rec_owner_combo = ttk.Combobox(form, textvariable=self.rec_owner, state='readonly', width=26)
            self.rec_owner_combo.grid(row=1, column=1, sticky='w', padx=5, pady=5)
            self.rec_owner_combo.bind('<<ComboboxSelected>>', lambda _e: self._update_record_form())

            ttk.Label(form, text='Component:').grid(row=1, column=2, sticky='w', padx=(20, 5), pady=5)
            self.rec_part_combo = ttk.Combobox(form, textvariable=self.rec_part, state='readonly', width=20)
            self.rec_part_combo.grid(row=1, column=3, sticky='w', padx=5, pady=5)
            self.rec_part_combo.bind('<<ComboboxSelected>>', lambda _e: self._update_record_form())

            ttk.Label(form, text='Date fitted:').grid(row=2, column=0, sticky='w', padx=5, pady=5)
            date_row = ttk.Frame(form)
            date_row.grid(row=2, column=1, sticky='w', padx=5, pady=5)
            self.rec_date_entry = ttk.Entry(date_row, textvariable=self.rec_date, width=12)
            self.rec_date_entry.pack(side='left')
            ttk.Button(date_row, text='Today', width=7, command=lambda: self._set_rec_date(0)).pack(side='left', padx=(6, 2))
            ttk.Button(date_row, text='Yesterday', width=9, command=lambda: self._set_rec_date(1)).pack(side='left')
            ttk.Label(form, text='(dd/mm/yyyy)', style='Hint.TLabel').grid(row=3, column=1, sticky='w', padx=5)

            ttk.Label(form, text='Brand:').grid(row=2, column=2, sticky='w', padx=(20, 5), pady=5)
            self.rec_brand_combo = ttk.Combobox(form, textvariable=self.rec_brand, width=20)
            self.rec_brand_combo.grid(row=2, column=3, sticky='w', padx=5, pady=5)
            ttk.Label(form, text='type a new brand or pick one used before', style='Hint.TLabel').grid(
                row=3, column=3, sticky='w', padx=5)

            self.rec_add_button = ttk.Button(form, text='Add Record', style='Accent.TButton', command=self.gui_add_record)
            self.rec_add_button.grid(row=2, column=4, rowspan=2, padx=(20, 5), sticky='w')
            self.rec_date_entry.bind('<Return>', lambda _e: self.gui_add_record())
            self.rec_brand_combo.bind('<Return>', lambda _e: self.gui_add_record())

            self.rec_info = tk.Label(form, text='', anchor='w', justify='left', bg='#E8F5E9', fg='#1B5E20',
                                     padx=10, pady=6, font=UI_FONT)
            self.rec_info.grid(row=4, column=0, columnspan=5, sticky='ew', padx=5, pady=(10, 0))
            form.columnconfigure(4, weight=1)
            self.rec_info.bind('<Configure>', lambda e: self.rec_info.configure(wraplength=max(200, e.width - 24)))

            hist = ttk.LabelFrame(parent, text='History for the selected item', padding=8)
            hist.pack(fill='both', expand=True, pady=(10, 0))
            top = ttk.Frame(hist)
            top.pack(fill='x', pady=(0, 6))
            self.rec_hist_title = ttk.Label(top, text='', font=UI_FONT_BOLD)
            self.rec_hist_title.pack(side='left')
            ttk.Button(top, text='Delete selected entry', command=self.gui_delete_entry).pack(side='right')
            ttk.Button(top, text='Edit selected entry...', command=self.gui_edit_entry).pack(side='right', padx=8)
            frame, self.rec_tree = make_tree(hist, ('n', 'date', 'brand', 'duration'))
            for col, title, width, stretch in [('n', '#', 50, False), ('date', 'Date fitted', 120, False),
                                               ('brand', 'Brand', 200, False), ('duration', 'Time in service', 200, True)]:
                self.rec_tree.heading(col, text=title)
                self.rec_tree.column(col, width=width, stretch=stretch, anchor='w')
            frame.pack(fill='both', expand=True)
            self.rec_tree.bind('<Double-1>', lambda _e: self.gui_edit_entry())

        def _set_rec_date(self, days_back):
            self.rec_date.set((datetime.now() - timedelta(days=days_back)).strftime('%d/%m/%Y'))

        def record_for(self, kind, owner, part):
            self.rec_kind.set(kind)
            self.rec_owner.set(owner)
            self.rec_part.set(part)
            self._update_record_form()
            self.tabs.select('record')
            self.rec_brand_combo.focus_set()

        def entries_for(self, kind, owner, part):
            if kind == 'Bike':
                return self.bike.get(owner, {}).get(part)
            return self.wheel.get(owner)

        def brands_for(self, part):
            counts = {}
            for parts in self.bike.values():
                for e in parts.get(part, []):
                    counts[e.get('brand', 'Unknown')] = counts.get(e.get('brand', 'Unknown'), 0) + 1
            if part == CASSETTE:
                for entries in self.wheel.values():
                    for e in entries:
                        counts[e.get('brand', 'Unknown')] = counts.get(e.get('brand', 'Unknown'), 0) + 1
            counts.pop('Unknown', None)
            return [b for b, _n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0].lower()))]

        def _update_record_form(self):
            kind = self.rec_kind.get()
            owners = list(self.bike) if kind == 'Bike' else list(self.wheel)
            self.rec_owner_combo['values'] = owners
            if self.rec_owner.get() not in owners:
                self.rec_owner.set(owners[0] if owners else '')
            self.rec_owner_label.configure(text='Bike:' if kind == 'Bike' else 'Wheelset:')
            if kind == 'Bike':
                parts = list(self.bike.get(self.rec_owner.get(), {}))
                self.rec_part_combo.configure(state='readonly')
            else:
                parts = [CASSETTE]
                self.rec_part_combo.configure(state='disabled')
            self.rec_part_combo['values'] = parts
            if self.rec_part.get() not in parts:
                self.rec_part.set(parts[0] if parts else '')

            part = self.rec_part.get()
            self.rec_brand_combo['values'] = self.brands_for(part) if part else []
            self._update_record_info()
            self._refresh_record_history()

        def _update_record_info(self):
            kind, owner, part = self.rec_kind.get(), self.rec_owner.get(), self.rec_part.get()
            entries = self.entries_for(kind, owner, part) if owner and part else None
            if not owner:
                text = ('No bikes yet - add one on the "Bikes & Parts" tab.' if kind == 'Bike'
                        else 'No wheelsets yet - add one on the "Bikes & Parts" tab.')
                colours = ('#FFF3CD', '#664D03')
            elif entries is None:
                text, colours = 'Choose a component.', ('#FFF3CD', '#664D03')
            else:
                row = next((r for r in get_inventory(
                    {owner: {part: entries}} if kind == 'Bike' else {}, {owner: entries} if kind != 'Bike' else {},
                    self.settings)), None)
                if row and row['age'] is not None:
                    text = (f"Currently fitted: {row['brand']} since {row['last_date']} ({row['age']} days ago). "
                            f"Service interval {row['threshold']} days - {status_text(row)}.")
                    palette = {'overdue': ('#F8D7DA', '#842029'), 'soon': ('#FFF3CD', '#664D03'), 'ok': ('#E8F5E9', '#1B5E20')}
                    colours = palette.get(row['status'], ('#E8F5E9', '#1B5E20'))
                else:
                    text = (f'No valid record yet for this item. Service interval: '
                            f'{threshold_for(part, self.settings)} days.')
                    colours = ('#E7EEF7', '#1F3A5F')
            self.rec_info.configure(text=text, bg=colours[0], fg=colours[1])

        def _refresh_record_history(self):
            tree = self.rec_tree
            tree.delete(*tree.get_children())
            kind, owner, part = self.rec_kind.get(), self.rec_owner.get(), self.rec_part.get()
            entries = self.entries_for(kind, owner, part) if owner and part else None
            if entries is None:
                self.rec_hist_title.configure(text='')
                return
            self.rec_hist_title.configure(text=f'{owner}  >  {part}')
            today = today_dt()
            for i in reversed(range(len(entries))):
                e = entries[i]
                start = parse_date(e['date'])
                is_last = (i == len(entries) - 1)
                end = today if is_last else parse_date(entries[i + 1]['date'])
                if start and end:
                    duration = f'{(end - start).days} days' + (' (current)' if is_last else '')
                else:
                    duration = '-'
                tree.insert('', 'end', iid=str(i), values=(i + 1, e['date'], e.get('brand', 'Unknown'), duration))

        def gui_add_record(self):
            kind, owner, part = self.rec_kind.get(), self.rec_owner.get(), self.rec_part.get()
            brand = self.rec_brand.get().strip() or 'Unknown'
            if not owner or not part:
                messagebox.showwarning('Missing Selection', 'Please choose a bike (or wheelset) and a component first.')
                return
            parsed = parse_date(self.rec_date.get())
            if not parsed:
                messagebox.showerror('Invalid Date', 'Please enter a valid date in dd/mm/yyyy format, e.g. 15/06/2026.')
                self.rec_date_entry.focus_set()
                return
            norm_date = parsed.strftime('%d/%m/%Y')
            history = self.entries_for(kind, owner, part)
            if history is None:
                messagebox.showwarning('Missing Selection', 'That component no longer exists. Please choose again.')
                self._update_record_form()
                return
            if parsed > today_dt() and not messagebox.askyesno(
                    'Date in the future', f'{norm_date} is in the future. Record it anyway?'):
                return
            if not is_newer_or_equal_date(norm_date, history):
                messagebox.showerror(
                    'Date Order Error',
                    f"Date {norm_date} is older than the last recorded entry ({history[-1]['date']}).\n\n"
                    'To correct an earlier entry, select it in the history list below and use "Edit selected entry".'
                )
                return
            self.push_undo(f'Added {part} record for {owner}')
            history.append({'date': norm_date, 'brand': brand})
            self.rec_brand.set('')
            self.commit(f'Recorded {part} ({brand}, {norm_date}) for {owner}')
            self.rec_brand_combo.focus_set()

        def _selected_history_index(self):
            selected = self.rec_tree.selection()
            if not selected:
                messagebox.showinfo('Select an entry', 'Click an entry in the history list first.')
                return None
            return int(selected[0])

        def gui_edit_entry(self):
            index = self._selected_history_index()
            if index is None:
                return
            kind, owner, part = self.rec_kind.get(), self.rec_owner.get(), self.rec_part.get()
            entries = self.entries_for(kind, owner, part)
            entry = entries[index]
            dialog = EntryDialog(self.root, 'Edit entry', entry['date'], entry.get('brand', 'Unknown'), self.brands_for(part))
            if not dialog.result:
                return
            new_date, new_brand = dialog.result
            new_dt = parse_date(new_date)
            prev_dt = parse_date(entries[index - 1]['date']) if index > 0 else None
            next_dt = parse_date(entries[index + 1]['date']) if index + 1 < len(entries) else None
            if (prev_dt and new_dt < prev_dt) or (next_dt and new_dt > next_dt):
                messagebox.showerror('Date Order Error',
                                     'The date must stay between the entries before and after it, so the history remains in order.')
                return
            self.push_undo(f'Edited {part} entry for {owner}')
            entries[index] = {'date': new_date, 'brand': new_brand}
            self.commit(f'Updated entry {index + 1} for {owner} > {part}')

        def gui_delete_entry(self):
            index = self._selected_history_index()
            if index is None:
                return
            kind, owner, part = self.rec_kind.get(), self.rec_owner.get(), self.rec_part.get()
            entries = self.entries_for(kind, owner, part)
            entry = entries[index]
            if not messagebox.askyesno('Delete entry', f"Delete the entry {entry['date']} ({entry.get('brand', 'Unknown')}) "
                                                      f'for {owner} > {part}?\n\n(You can undo this with Ctrl+Z.)'):
                return
            self.push_undo(f'Deleted {part} entry for {owner}')
            entries.pop(index)
            self.commit(f"Deleted {entry['date']} entry for {owner} > {part}")

        # ----- Analysis tab --------------------------------------------------------------------
        def _build_analysis(self, parent):
            ttk.Label(parent, text='How long do components last, and which brands last longest?',
                      font=('Segoe UI', 12, 'bold')).pack(anchor='w')
            self.analysis_note = ttk.Label(parent, text='', style='Hint.TLabel')
            self.analysis_note.pack(anchor='w', pady=(0, 6))

            ttk.Label(parent, text='1. Overall replacement rate (needs 2+ recorded dates per component)',
                      font=UI_FONT_BOLD).pack(anchor='w', pady=(4, 2))
            frame, self.overall_tree = make_tree(parent, ('cycles', 'avg', 'minmax', 'rate'), show='tree headings', height=7)
            self.overall_tree.heading('#0', text='Component')
            self.overall_tree.column('#0', width=190, stretch=False)
            for col, title, w in [('cycles', 'Completed cycles', 130), ('avg', 'Average lifespan', 150),
                                  ('minmax', 'Shortest - longest', 190), ('rate', 'Changes per year', 150)]:
                self.overall_tree.heading(col, text=title)
                self.overall_tree.column(col, width=w, stretch=(col == 'rate'))
            frame.pack(fill='both', expand=True)

            ttk.Label(parent, text='2. Brand vs. usable lifespan (longest first, per component)',
                      font=UI_FONT_BOLD).pack(anchor='w', pady=(10, 2))
            frame, self.brand_tree = make_tree(parent, ('brand', 'samples', 'avg', 'rate'), show='tree headings', height=9)
            self.brand_tree.heading('#0', text='Component')
            self.brand_tree.column('#0', width=190, stretch=False)
            for col, title, w in [('brand', 'Manufacturer', 190), ('samples', 'Sample size', 120),
                                  ('avg', 'Average usable life', 170), ('rate', 'Replacement rate', 150)]:
                self.brand_tree.heading(col, text=title)
                self.brand_tree.column(col, width=w, stretch=(col == 'rate'))
            frame.pack(fill='both', expand=True)

        def refresh_analysis(self):
            for tree in (self.overall_tree, self.brand_tree):
                tree.delete(*tree.get_children())
            overall_rows, brand_rows = compute_analysis_tables(self.bike, self.wheel)

            def base_part(label):
                return label.split(' (')[0]

            for row in overall_rows:
                colour = colour_for(self.settings, 'components', base_part(row[0]))
                self.overall_tree.insert('', 'end', text=row[0], image=self.swatch(colour), values=row[1:])
            for row in brand_rows:
                colour = colour_for(self.settings, 'components', base_part(row[0]))
                self.brand_tree.insert('', 'end', text=row[0], image=self.swatch(colour), values=row[1:])
            if overall_rows:
                self.analysis_note.configure(text='Lifespan = days between one fitting and the next replacement of the same component.')
            else:
                self.analysis_note.configure(
                    text='Nothing to analyse yet: record at least two dates for a component (on the "Log a Change" tab).')

        # ----- Bikes & Parts tab ------------------------------------------------------------------
        def _build_manage(self, parent):
            for col in range(3):
                parent.columnconfigure(col, weight=1, uniform='manage')
            parent.rowconfigure(0, weight=1)

            def make_list(frame):
                box = tk.Listbox(frame, exportselection=False, font=UI_FONT, activestyle='none',
                                 selectbackground='#1F5FA8', selectforeground='white', height=10)
                box.pack(fill='both', expand=True)
                return box

            bikes = ttk.LabelFrame(parent, text='1. Bikes', padding=8)
            bikes.grid(row=0, column=0, sticky='nsew', padx=(0, 8))
            self.m_bikes = make_list(bikes)
            self.m_bikes.bind('<<ListboxSelect>>', lambda _e: self._refresh_manage_parts())
            row = ttk.Frame(bikes)
            row.pack(fill='x', pady=(8, 0))
            ttk.Button(row, text='Add...', command=self.manage_add_bike).pack(side='left')
            ttk.Button(row, text='Rename...', command=self.manage_rename_bike).pack(side='left', padx=6)
            ttk.Button(row, text='Remove...', command=self.manage_remove_bike).pack(side='left')

            parts = ttk.LabelFrame(parent, text='2. Components on the selected bike', padding=8)
            parts.grid(row=0, column=1, sticky='nsew', padx=(0, 8))
            self.m_parts = make_list(parts)
            self.m_part_names = []
            row = ttk.Frame(parts)
            row.pack(fill='x', pady=(8, 0))
            ttk.Button(row, text='Add to this bike...', command=lambda: self.manage_add_part(all_bikes=False)).pack(side='left')
            ttk.Button(row, text='Add to ALL bikes...', command=lambda: self.manage_add_part(all_bikes=True)).pack(side='left', padx=6)
            row = ttk.Frame(parts)
            row.pack(fill='x', pady=(6, 0))
            ttk.Button(row, text='Remove from this bike...', command=lambda: self.manage_remove_part(all_bikes=False)).pack(side='left')
            ttk.Button(row, text='Remove from ALL bikes...', command=lambda: self.manage_remove_part(all_bikes=True)).pack(side='left', padx=6)

            wheels = ttk.LabelFrame(parent, text='3. Wheelsets (cassette history)', padding=8)
            wheels.grid(row=0, column=2, sticky='nsew')
            self.m_wheels = make_list(wheels)
            row = ttk.Frame(wheels)
            row.pack(fill='x', pady=(8, 0))
            ttk.Button(row, text='Add...', command=self.manage_add_wheel).pack(side='left')
            ttk.Button(row, text='Rename...', command=self.manage_rename_wheel).pack(side='left', padx=6)
            ttk.Button(row, text='Remove...', command=self.manage_remove_wheel).pack(side='left')

            ttk.Label(parent, text='Removing something deletes its records, but you can undo it straight away with Ctrl+Z.',
                      style='Hint.TLabel').grid(row=1, column=0, columnspan=3, sticky='w', pady=(8, 0))

        @staticmethod
        def _selected_name(listbox):
            sel = listbox.curselection()
            return listbox.get(sel[0]) if sel else None

        @staticmethod
        def _select_name(listbox, name):
            names = listbox.get(0, tk.END)
            if name in names:
                listbox.selection_clear(0, tk.END)
                listbox.selection_set(names.index(name))
                listbox.see(names.index(name))

        def _refresh_manage(self):
            keep_bike = self._selected_name(self.m_bikes)
            keep_wheel = self._selected_name(self.m_wheels)
            self.m_bikes.delete(0, tk.END)
            for name in self.bike:
                self.m_bikes.insert(tk.END, name)
            self.m_wheels.delete(0, tk.END)
            for name in self.wheel:
                self.m_wheels.insert(tk.END, name)
            if keep_bike in self.bike:
                self._select_name(self.m_bikes, keep_bike)
            elif self.bike:
                self.m_bikes.selection_set(0)
            if keep_wheel in self.wheel:
                self._select_name(self.m_wheels, keep_wheel)
            self._refresh_manage_parts()

        def _refresh_manage_parts(self):
            self.m_parts.delete(0, tk.END)
            self.m_part_names = []
            bike_name = self._selected_name(self.m_bikes)
            for part, entries in self.bike.get(bike_name, {}).items():
                self.m_part_names.append(part)
                self.m_parts.insert(tk.END, f'{part}   ({len(entries)} record{"s" if len(entries) != 1 else ""})')

        def _ask_name(self, title, prompt, existing, initial=''):
            name = simpledialog.askstring(title, prompt, initialvalue=initial, parent=self.root)
            if not name or not name.strip():
                return None
            name = name.strip()
            if name != initial and name in existing:
                messagebox.showwarning('Already exists', f"'{name}' already exists.")
                return None
            return name

        def manage_add_bike(self):
            name = self._ask_name('Add Bike', 'Bike name:', self.bike)
            if not name:
                return
            self.push_undo(f"Added bike '{name}'")
            self.bike[name] = {k: [] for k in get_default_hardware_keys(self.bike)}
            self.commit(f"Added bike '{name}' (with the usual components - adjust them in column 2)")
            self._select_name(self.m_bikes, name)
            self._refresh_manage_parts()

        def manage_rename_bike(self):
            old = self._selected_name(self.m_bikes)
            if not old:
                messagebox.showinfo('Select a bike', 'Select a bike in the list first.')
                return
            new = self._ask_name('Rename Bike', 'New name:', self.bike, initial=old)
            if not new or new == old:
                return
            self.push_undo(f"Renamed bike '{old}'")
            self.bike = {(new if k == old else k): v for k, v in self.bike.items()}
            store = self.settings['colours']['bikes']
            if old in store:
                store[new] = store.pop(old)
            self.commit(f"Renamed '{old}' to '{new}'")
            self._select_name(self.m_bikes, new)
            self._refresh_manage_parts()

        def manage_remove_bike(self):
            name = self._selected_name(self.m_bikes)
            if not name:
                messagebox.showinfo('Select a bike', 'Select a bike in the list first.')
                return
            count = sum(len(e) for e in self.bike[name].values())
            if not messagebox.askyesno('Remove bike', f"Remove '{name}' and its {count} record(s)?", icon='warning'):
                return
            self.push_undo(f"Removed bike '{name}'")
            del self.bike[name]
            self.commit(f"Removed bike '{name}'")

        def manage_add_part(self, all_bikes):
            bike_name = self._selected_name(self.m_bikes)
            if not all_bikes and not bike_name:
                messagebox.showinfo('Select a bike', 'Select a bike in column 1 first (or use "Add to ALL bikes").')
                return
            if not self.bike:
                messagebox.showinfo('No bikes', 'Add a bike first.')
                return
            name = simpledialog.askstring('Add Component', 'Component name (e.g. BrakePads):', parent=self.root)
            if not name or not name.strip():
                return
            name = name.strip()
            targets = list(self.bike) if all_bikes else [bike_name]
            if all(name in self.bike[b] for b in targets):
                messagebox.showinfo('Already there', f"'{name}' is already on {'every bike' if all_bikes else bike_name}.")
                return
            self.push_undo(f"Added component '{name}'")
            for b in targets:
                self.bike[b].setdefault(name, [])
            self.commit(f"Added '{name}' to {'all bikes' if all_bikes else bike_name}")

        def manage_remove_part(self, all_bikes):
            bike_name = self._selected_name(self.m_bikes)
            sel = self.m_parts.curselection()
            if not sel or not bike_name:
                messagebox.showinfo('Select a component', 'Select a bike in column 1 and a component in column 2 first.')
                return
            part = self.m_part_names[sel[0]]
            targets = [b for b in self.bike if part in self.bike[b]] if all_bikes else [bike_name]
            count = sum(len(self.bike[b][part]) for b in targets)
            where = f'all {len(targets)} bike(s)' if all_bikes else f"'{bike_name}'"
            if not messagebox.askyesno('Remove component', f"Remove '{part}' from {where}, deleting {count} record(s)?", icon='warning'):
                return
            self.push_undo(f"Removed component '{part}'")
            for b in targets:
                self.bike[b].pop(part, None)
            self.commit(f"Removed '{part}' from {where}")

        def manage_add_wheel(self):
            name = self._ask_name('Add Wheelset', 'Wheelset name:', self.wheel)
            if not name:
                return
            self.push_undo(f"Added wheelset '{name}'")
            self.wheel[name] = []
            self.commit(f"Added wheelset '{name}'")
            self._select_name(self.m_wheels, name)

        def manage_rename_wheel(self):
            old = self._selected_name(self.m_wheels)
            if not old:
                messagebox.showinfo('Select a wheelset', 'Select a wheelset in the list first.')
                return
            new = self._ask_name('Rename Wheelset', 'New name:', self.wheel, initial=old)
            if not new or new == old:
                return
            self.push_undo(f"Renamed wheelset '{old}'")
            self.wheel = {(new if k == old else k): v for k, v in self.wheel.items()}
            store = self.settings['colours']['wheels']
            if old in store:
                store[new] = store.pop(old)
            self.commit(f"Renamed '{old}' to '{new}'")
            self._select_name(self.m_wheels, new)

        def manage_remove_wheel(self):
            name = self._selected_name(self.m_wheels)
            if not name:
                messagebox.showinfo('Select a wheelset', 'Select a wheelset in the list first.')
                return
            if not messagebox.askyesno('Remove wheelset', f"Remove '{name}' and its {len(self.wheel[name])} record(s)?", icon='warning'):
                return
            self.push_undo(f"Removed wheelset '{name}'")
            del self.wheel[name]
            self.commit(f"Removed wheelset '{name}'")

        # ----- Settings tab ----------------------------------------------------------------------------
        def _build_settings(self, parent):
            parent.columnconfigure(0, weight=3, uniform='settings')
            parent.columnconfigure(1, weight=2, uniform='settings')
            parent.rowconfigure(0, weight=1)

            left = ttk.LabelFrame(parent, text='Service intervals - how many days before a component is flagged', padding=8)
            left.grid(row=0, column=0, sticky='nsew', padx=(0, 8))
            ttk.Label(left, text='Double-click a component to change its interval.', style='Hint.TLabel').pack(anchor='w', pady=(0, 4))
            frame, self.th_tree = make_tree(left, ('days', 'source'), show='tree headings')
            self.th_tree.heading('#0', text='Component')
            self.th_tree.heading('days', text='Interval (days)')
            self.th_tree.heading('source', text='Set by')
            self.th_tree.column('#0', width=190, stretch=True)
            self.th_tree.column('days', width=110, anchor='e', stretch=False)
            self.th_tree.column('source', width=110, stretch=False)
            frame.pack(fill='both', expand=True)
            self.th_tree.bind('<Double-1>', lambda _e: self.settings_edit_interval())
            row = ttk.Frame(left)
            row.pack(fill='x', pady=(8, 0))
            ttk.Button(row, text='Change interval...', command=self.settings_edit_interval).pack(side='left')
            ttk.Button(row, text='Reset selected', command=self.settings_reset_interval).pack(side='left', padx=6)
            ttk.Button(row, text='Reset all to factory defaults', command=self.settings_reset_all_intervals).pack(side='left')

            general = ttk.Frame(left)
            general.pack(fill='x', pady=(10, 0))
            self.default_days_var = tk.StringVar()
            self.soon_pct_var = tk.StringVar()
            ttk.Label(general, text='Interval for components not listed above:').grid(row=0, column=0, sticky='w', pady=3)
            self.default_days_spin = ttk.Spinbox(general, from_=1, to=5000, width=7, textvariable=self.default_days_var,
                                                 command=self._apply_general_settings)
            self.default_days_spin.grid(row=0, column=1, padx=6)
            ttk.Label(general, text='days').grid(row=0, column=2, sticky='w')
            ttk.Label(general, text='Show "Due soon" once this much of the interval is used:').grid(row=1, column=0, sticky='w', pady=3)
            self.soon_pct_spin = ttk.Spinbox(general, from_=50, to=100, width=7, textvariable=self.soon_pct_var,
                                             command=self._apply_general_settings)
            self.soon_pct_spin.grid(row=1, column=1, padx=6)
            ttk.Label(general, text='%').grid(row=1, column=2, sticky='w')
            for spin in (self.default_days_spin, self.soon_pct_spin):
                spin.bind('<Return>', lambda _e: self._apply_general_settings())
                spin.bind('<FocusOut>', lambda _e: self._apply_general_settings())

            right = ttk.LabelFrame(parent, text='Colours', padding=8)
            right.grid(row=0, column=1, sticky='nsew')
            ttk.Label(right, text='Double-click an item to pick a new colour.', style='Hint.TLabel').pack(anchor='w', pady=(0, 4))
            frame, self.col_tree = make_tree(right, ('kind',), show='tree headings')
            self.col_tree.heading('#0', text='Name')
            self.col_tree.heading('kind', text='Type')
            self.col_tree.column('#0', width=180, stretch=True)
            self.col_tree.column('kind', width=90, stretch=False)
            frame.pack(fill='both', expand=True)
            self.col_tree.bind('<Double-1>', lambda _e: self.settings_change_colour())
            row = ttk.Frame(right)
            row.pack(fill='x', pady=(8, 0))
            ttk.Button(row, text='Change colour...', command=self.settings_change_colour).pack(side='left')
            ttk.Button(row, text='Reset all colours', command=self.settings_reset_colours).pack(side='left', padx=6)

        def components_for_settings(self):
            names = self.components_in_use()
            for name in list(self.settings['thresholds']) + [CASSETTE]:
                if name not in names:
                    names.append(name)
            return sorted(names, key=str.lower)

        def refresh_settings(self):
            keep = self._selected_part_setting()
            self.th_tree.delete(*self.th_tree.get_children())
            self.th_items = {}
            for n, part in enumerate(self.components_for_settings()):
                custom = part in self.settings['thresholds']
                days = threshold_for(part, self.settings)
                if not custom:
                    source = 'Default'
                elif AGE_THRESHOLDS_DAYS.get(part) == days:
                    source = 'Factory'
                else:
                    source = 'You'
                iid = self.th_tree.insert('', 'end', iid=f't{n}', text=part,
                                          image=self.swatch(colour_for(self.settings, 'components', part)),
                                          values=(days, source))
                self.th_items[iid] = part
                if part == keep:
                    self.th_tree.selection_set(iid)
            if str(self.default_days_var.get()) != str(self.settings['default_threshold']):
                self.default_days_var.set(self.settings['default_threshold'])
            if str(self.soon_pct_var.get()) != str(self.settings['due_soon_pct']):
                self.soon_pct_var.set(self.settings['due_soon_pct'])

            keep_col = self.col_items.get((self.col_tree.selection() or [None])[0])
            self.col_tree.delete(*self.col_tree.get_children())
            self.col_items = {}
            entries = ([('Bike', 'bikes', n) for n in self.bike] + [('Wheelset', 'wheels', n) for n in self.wheel]
                       + [('Component', 'components', n) for n in self.components_for_settings()])
            for n, (kind, group, name) in enumerate(entries):
                colour = colour_for(self.settings, group, name)
                tag = f'c{n}'
                self.col_tree.tag_configure(tag, background=colour, foreground=text_on(colour))
                iid = self.col_tree.insert('', 'end', iid=tag, text=name, values=(kind,), tags=(tag,))
                self.col_items[iid] = (group, name)
                if keep_col == (group, name):
                    self.col_tree.selection_set(iid)

        def _selected_part_setting(self):
            sel = self.th_tree.selection()
            return self.th_items.get(sel[0]) if sel else None

        def settings_edit_interval(self):
            part = self._selected_part_setting()
            if not part:
                messagebox.showinfo('Select a component', 'Click a component in the list first.')
                return
            current = threshold_for(part, self.settings)
            days = simpledialog.askinteger('Service interval', f'Days before {part} is flagged as overdue:',
                                           initialvalue=current, minvalue=1, maxvalue=5000, parent=self.root)
            if days is None or days == current:
                return
            self.push_undo(f'Changed {part} interval')
            self.settings['thresholds'][part] = days
            self.commit(f'{part} interval set to {days} days')

        def settings_reset_interval(self):
            part = self._selected_part_setting()
            if not part:
                messagebox.showinfo('Select a component', 'Click a component in the list first.')
                return
            self.push_undo(f'Reset {part} interval')
            if part in AGE_THRESHOLDS_DAYS:
                self.settings['thresholds'][part] = AGE_THRESHOLDS_DAYS[part]
            else:
                self.settings['thresholds'].pop(part, None)
            self.commit(f'{part} interval reset')

        def settings_reset_all_intervals(self):
            if not messagebox.askyesno('Reset intervals', 'Reset every service interval to the factory defaults?'):
                return
            self.push_undo('Reset all intervals')
            self.settings['thresholds'] = dict(AGE_THRESHOLDS_DAYS)
            self.settings['default_threshold'] = DEFAULT_THRESHOLD_DAYS
            self.settings['due_soon_pct'] = DEFAULT_DUE_SOON_PCT
            self.commit('All intervals reset to factory defaults')

        def _apply_general_settings(self):
            try:
                days = int(self.default_days_var.get())
                pct = int(self.soon_pct_var.get())
                if not (_valid_days(days) and 50 <= pct <= 100):
                    raise ValueError
            except ValueError:
                self.default_days_var.set(self.settings['default_threshold'])
                self.soon_pct_var.set(self.settings['due_soon_pct'])
                self.set_status('Intervals must be whole numbers (1-5000 days, 50-100 %).', error=True)
                return
            if days == self.settings['default_threshold'] and pct == self.settings['due_soon_pct']:
                return
            self.push_undo('Changed general settings')
            self.settings['default_threshold'] = days
            self.settings['due_soon_pct'] = pct
            self.commit('Interval settings updated')

        def settings_change_colour(self):
            sel = self.col_tree.selection()
            if not sel:
                messagebox.showinfo('Select an item', 'Click an item in the colour list first.')
                return
            group, name = self.col_items[sel[0]]
            current = colour_for(self.settings, group, name)
            _rgb_value, chosen = colorchooser.askcolor(color=current, title=f'Colour for {name}', parent=self.root)
            if not chosen or chosen.lower() == current.lower():
                return
            self.push_undo(f'Changed colour of {name}')
            self.settings['colours'][group][name] = chosen
            self.commit(f'Colour for {name} updated')

        def settings_reset_colours(self):
            if not messagebox.askyesno('Reset colours', 'Reset every bike, wheelset and component colour to the automatic choices?'):
                return
            self.push_undo('Reset colours')
            self.settings['colours'] = {'bikes': {}, 'wheels': {}, 'components': {}}
            self.commit('Colours reset')

        # ----- shared actions: undo, save, refresh -------------------------------------------------
        def push_undo(self, label):
            self.undo_stack.append((label, copy.deepcopy(self.bike), copy.deepcopy(self.wheel), copy.deepcopy(self.settings)))
            del self.undo_stack[:-MAX_UNDO]
            self._update_undo_state()

        def _update_undo_state(self):
            if self.undo_stack:
                self.undo_button.configure(state='normal')
                self.edit_menu.entryconfig(0, state='normal', label=f'Undo: {self.undo_stack[-1][0]}')
            else:
                self.undo_button.configure(state='disabled')
                self.edit_menu.entryconfig(0, state='disabled', label='Undo')

        def undo(self):
            if not self.undo_stack:
                return
            label, bike, wheel, settings = self.undo_stack.pop()
            self.bike, self.wheel, self.settings = bike, wheel, settings
            self._update_undo_state()
            self.commit(f'Undid: {label}')

        def save(self):
            try:
                save_database(self.filepath, self.bike, self.wheel, self.settings)
            except OSError as exc:
                self.dirty = True
                logging.exception('Save failed')
                self.set_status('NOT SAVED - see message', error=True)
                messagebox.showerror(
                    'Could not save',
                    f'The database could not be saved to:\n{self.filepath}\n\n{exc}\n\n'
                    'The folder may be read-only. Use "Open / Switch Database..." to choose a writable location '
                    '(for example your Documents folder).'
                )
                return False
            self.dirty = False
            return True

        def commit(self, message):
            """Save to disk, redraw everything and tell the user what happened."""
            ok = self.save()
            self.refresh_all()
            if ok:
                self.set_status(f'{message}   -   saved {datetime.now():%H:%M:%S}')

        def manual_save(self):
            if self.save():
                self.set_status(f'Saved to {self.filepath} at {datetime.now():%H:%M:%S}')

        def manual_backup(self):
            path = backup_database(self.filepath)
            if path:
                messagebox.showinfo('Backup created', f'A backup copy was saved to:\n{path}')
            else:
                messagebox.showwarning('Backup failed', 'The backup could not be created. Details are in the log file.')

        def on_close(self):
            if self.dirty and not self.save():
                if not messagebox.askyesno('Exit anyway?', 'Your latest changes could not be saved. Exit anyway?'):
                    return
            self.root.destroy()

        def switch_database_file(self):
            """Allows loading or creating a JSON database at any custom path (e.g., USB drive)."""
            chosen = filedialog.asksaveasfilename(
                title='Open Existing or Create New Hardware JSON Database',
                initialdir=os.path.dirname(self.filepath),
                initialfile=os.path.basename(self.filepath),
                defaultextension='.json',
                filetypes=[('JSON Database', '*.json'), ('All Files', '*.*')],
                confirmoverwrite=False
            )
            if not chosen:
                return
            if self.dirty:
                self.save()
            try:
                bike, wheel, settings = load_database_file(chosen)
            except DatabaseError as exc:
                messagebox.showerror('Cannot open database', f'{exc}\n\nThe current database is still open.')
                return
            self.filepath = chosen
            self.undo_stack.clear()
            if bike is None:
                self.bike, self.wheel, self.settings = {}, {}, default_settings()
                self.run_first_time_dialog()
            else:
                self.bike, self.wheel, self.settings = bike, wheel, settings
                backup_database(chosen)
            self.path_var.set(self.filepath)
            self._update_undo_state()
            self.clear_filters()
            self.refresh_all()
            self.set_status(f'Opened {self.filepath}')

        def refresh_all(self):
            self._ensure_colours()
            self._update_banner()
            self.refresh_overview()
            self._update_record_form()
            self.refresh_analysis()
            self._refresh_manage()
            self.refresh_settings()
            self._update_undo_state()

        def _update_banner(self):
            rows = get_inventory(self.bike, self.wheel, self.settings)
            overdue = [r for r in rows if r['status'] == 'overdue']
            soon = [r for r in rows if r['status'] == 'soon']
            if overdue:
                overdue.sort(key=lambda r: -(r['age'] - r['threshold']))
                names = ', '.join(
                    f"{r['owner']} {r['part']}" if r['kind'] == 'Bike' else f"{r['owner']} cassette"
                    for r in overdue[:3])
                more = f' and {len(overdue) - 3} more' if len(overdue) > 3 else ''
                text = f'{len(overdue)} item(s) overdue for service: {names}{more}.  Click here to show them.'
                self.banner.configure(bg='#F8D7DA', fg='#842029', cursor='hand2')
                self.banner_filter = 'Overdue'
            elif soon:
                text = f'Nothing overdue, but {len(soon)} item(s) are due soon.  Click here to show them.'
                self.banner.configure(bg='#FFF3CD', fg='#664D03', cursor='hand2')
                self.banner_filter = 'Due soon'
            elif rows:
                text = 'All tracked components are within their recommended service intervals.'
                self.banner.configure(bg='#D1E7DD', fg='#0F5132', cursor='')
                self.banner_filter = None
            else:
                text = 'Welcome! Start on the "Bikes & Parts" tab by adding a bike or wheelset.'
                self.banner.configure(bg='#E7EEF7', fg='#1F3A5F', cursor='')
                self.banner_filter = None
            self.banner.configure(text=text)

        # ----- help ----------------------------------------------------------------------------------------
        def show_guide(self):
            messagebox.showinfo(
                'Quick Guide',
                'OVERVIEW  - every component on every bike plus wheelset cassettes in one list.\n'
                '   Use the filters, click headings to sort, double-click a row to log a change.\n\n'
                'LOG A CHANGE  - record a new chain, cassette, etc. Fix mistakes by editing or deleting history entries.\n\n'
                'LIFESPAN ANALYSIS  - average lifespan per component and per brand.\n\n'
                'BIKES & PARTS  - add, rename or remove bikes, wheelsets and component types.\n\n'
                'SETTINGS  - change service intervals and colours.\n\n'
                'Everything is saved automatically. Ctrl+Z undoes the last change.\n'
                'Ctrl+1 to Ctrl+5 switch tabs, Ctrl+F searches.'
            )

        def show_about(self):
            messagebox.showinfo(
                'About',
                f'{APP_TITLE}\nVersion {APP_VERSION}\n\nDatabase: {self.filepath}\n'
                f'Backups: {os.path.join(get_support_dir(), "Backups")}\n'
                f'Log file: {LOG_PATH or "not available"}'
            )

        def _report_callback_exception(self, exc_type, exc_value, exc_tb):
            logging.error('Unhandled GUI error', exc_info=(exc_type, exc_value, exc_tb))
            messagebox.showerror(
                'Unexpected error',
                f'Something went wrong:\n\n{exc_value}\n\nYour data is safe (changes are saved after every action).\n'
                f'Details were written to:\n{LOG_PATH or "(log file unavailable)"}',
                parent=self.root
            )


# ---------------------------------------------------------------------------
# Terminal (CLI) Interface
# ---------------------------------------------------------------------------

def fancy_print(rows, headers):
    if not rows:
        print(CYEL + '\nNo records to display.\n' + CEND)
        return
    if tabulate:
        print(tabulate(rows, tablefmt='fancy_grid', headers=headers))
    else:
        print(' | '.join(headers))
        for r in rows:
            print(' | '.join(str(x) for x in r))


def prompt_date(prompt_text='\nEnter date (dd/mm/yyyy) or "q" to cancel: '):
    while True:
        raw = input(CGRE + prompt_text + CEND).strip()
        if raw.lower() == 'q':
            return None
        parsed = parse_date(raw)
        if parsed:
            return parsed.strftime('%d/%m/%Y')
        print(CRED + 'Invalid date. Please use dd/mm/yyyy format (e.g., 15/06/2025).' + CEND)


def prompt_brand():
    brand = input(CGRE + 'Enter manufacturer / brand (or press Enter for Unknown): ' + CEND).strip()
    return brand if brand else 'Unknown'


def cli_first_run_setup():
    print(CRED + '\nNo existing database found. Starting first-run setup.\n' + CEND)
    print('1 - Set up my own bikes, wheels, and custom hardware categories')
    print('2 - Load sample test database (2 bikes, 2 wheelsets with brand history)')

    setup_choice = input(CGRE + '\nChoose setup option (1 or 2): ' + CEND).strip()
    if setup_choice == '2':
        return create_dummy_data()

    print(CMAG + f'\nDefault hardware tracked per bike: {", ".join(DEFAULT_HARDWARE)}' + CEND)
    custom_prompt = input(CGRE + 'Use default hardware list? (y/n): ' + CEND).strip().lower()
    if custom_prompt == 'n':
        raw_keys = input(CGRE + 'Enter comma-separated hardware items: ' + CEND).strip()
        hardware_template = [k.strip() for k in raw_keys.split(',') if k.strip()] or list(DEFAULT_HARDWARE)
    else:
        hardware_template = list(DEFAULT_HARDWARE)

    bike, wheel = {}, {}
    while True:
        new_bike = input(CGRE + '\nEnter a bike name to add (or press Enter to finish bikes): ' + CEND).strip()
        if not new_bike:
            break
        bike[new_bike] = {hw: [] for hw in hardware_template}

    while True:
        new_wheel = input(CGRE + '\nEnter a wheelset name to add (or press Enter to finish wheels): ' + CEND).strip()
        if not new_wheel:
            break
        wheel[new_wheel] = []

    return bike, wheel


def run_cli(filepath):
    try:
        bike, wheel, settings = load_database_file(filepath)
    except DatabaseError as exc:
        print(CRED + f'\n{exc}\n\nNothing has been changed.' + CEND)
        return
    if bike is None:
        bike, wheel = cli_first_run_setup()
        settings = default_settings()
        save_database(filepath, bike, wheel, settings)

    while True:
        print(CBRT + '\n====================================================' + CEND)
        print(CBRT + '   ChickenLegs Bike Hardware Maintenance Database   ' + CEND)
        print(CBRT + '====================================================\n' + CEND)

        alerts = get_age_alerts(bike, wheel, settings)
        if alerts:
            print(CYEL + CBRT + 'Maintenance Age Alerts:' + CEND)
            for a in alerts:
                print(CYEL + f'  * {a}' + CEND)
            print()

        print('1 - Wheel / Cassette Records (View or Add)')
        print('2 - Bike History (View Specific Bike or Add Bike)')
        print('3 - Update Bike Hardware Record')
        print('4 - Full Hardware & Wheel Status Tables')
        print('5 - Lifespan & Manufacturer Analysis')
        print('6 - Maintenance Mode (Edit/Delete Entries & Categories)')
        print('7 - Save and Exit (or press "q")')

        choice = input(CGRE + '\nSelect an option (1-7): ' + CEND).strip().lower()

        if choice == '1':
            w_keys = list(wheel.keys())
            for idx, w in enumerate(w_keys, 1):
                print(f'{idx} - {w}')
            print(f'{len(w_keys) + 1} - Add new wheel')
            sel = input(CGRE + 'Select wheel number (or "q"): ' + CEND).strip().lower()
            if sel == str(len(w_keys) + 1):
                name = input(CGRE + 'New wheelset name: ' + CEND).strip()
                if name:
                    wheel[name] = []
            elif sel.isdigit() and 1 <= int(sel) <= len(w_keys):
                w_name = w_keys[int(sel) - 1]
                fancy_print([[w_name, format_history(wheel[w_name])]], ['Wheel', 'History'])
                d = prompt_date()
                if d and is_newer_or_equal_date(d, wheel[w_name]):
                    wheel[w_name].append({'date': d, 'brand': prompt_brand()})

        elif choice == '2':
            b_keys = list(bike.keys())
            for idx, b in enumerate(b_keys, 1):
                print(f'{idx} - {b}')
            print(f'{len(b_keys) + 1} - Add new bike')
            sel = input(CGRE + 'Select bike number (or "q"): ' + CEND).strip().lower()
            if sel == str(len(b_keys) + 1):
                name = input(CGRE + 'New bike name: ' + CEND).strip()
                if name:
                    bike[name] = {k: [] for k in get_default_hardware_keys(bike)}
            elif sel.isdigit() and 1 <= int(sel) <= len(b_keys):
                b_name = b_keys[int(sel) - 1]
                rows = [[p, format_history(e)] for p, e in bike[b_name].items()]
                fancy_print(rows, [f'{b_name} - Hardware', 'History'])

        elif choice == '3':
            b_keys = list(bike.keys())
            for idx, b in enumerate(b_keys, 1):
                print(f'{idx} - {b}')
            sel = input(CGRE + 'Select bike number: ' + CEND).strip()
            if sel.isdigit() and 1 <= int(sel) <= len(b_keys):
                b_name = b_keys[int(sel) - 1]
                parts = list(bike[b_name].keys())
                for idx, p in enumerate(parts, 1):
                    print(f'{idx} - {p}')
                p_sel = input(CGRE + 'Select hardware number: ' + CEND).strip()
                if p_sel.isdigit() and 1 <= int(p_sel) <= len(parts):
                    part = parts[int(p_sel) - 1]
                    d = prompt_date()
                    if d and is_newer_or_equal_date(d, bike[b_name][part]):
                        bike[b_name][part].append({'date': d, 'brand': prompt_brand()})

        elif choice == '4':
            b_rows = [[b, p, format_history(e)] for b, parts in bike.items() for p, e in parts.items()]
            w_rows = [[w, format_history(e)] for w, e in wheel.items()]
            fancy_print(b_rows, ['Bike', 'Hardware', 'History'])
            fancy_print(w_rows, ['Wheel', 'Cassette History'])

        elif choice == '5':
            overall_rows, brand_rows = compute_analysis_tables(bike, wheel)
            fancy_print(overall_rows, ['Component', 'Cycles', 'Avg Lifespan', 'Min - Max', 'Rate'])
            fancy_print(brand_rows, ['Component', 'Manufacturer', 'Samples', 'Avg Life', 'Rate'])

        elif choice == '6':
            new_cat = input(CGRE + 'Enter new hardware category to add to all bikes (or Enter to skip): ' + CEND).strip()
            if new_cat:
                for b_name in bike:
                    bike[b_name].setdefault(new_cat, [])

        elif choice in ('7', 'q'):
            save_database(filepath, bike, wheel, settings)
            print(CMAG + f'Saved to {filepath}' + CEND)
            break


# ---------------------------------------------------------------------------
# Entry Point
# ---------------------------------------------------------------------------

def launch_gui():
    """Starts the GUI. Any failure to START (not later errors) is raised so main() can fall back to the CLI."""
    if not HAS_TK:
        raise RuntimeError('Tkinter is not available in this Python environment.')
    root = tk.Tk()
    try:
        HardwareDatabaseGUI(root, DATA_FILE)
    except BaseException:
        try:
            root.destroy()
        except Exception:
            pass
        raise
    root.mainloop()


def main():
    setup_logging()
    if '--cli' in sys.argv:
        new_console = ensure_console()
        run_cli(DATA_FILE)
        if new_console:
            input('\nPress Enter to close this window...')
        return
    try:
        launch_gui()
    except StartupAbort:
        return
    except Exception as exc:
        # Only now - because the GUI could not start - is a console window shown.
        logging.exception('GUI failed to start')
        new_console = ensure_console()
        print(CRED + f'\nThe graphical interface could not start: {exc}' + CEND)
        if LOG_PATH:
            print(f'Details were written to {LOG_PATH}')
        print('Falling back to the text interface.\n')
        run_cli(DATA_FILE)
        if new_console:
            input('\nPress Enter to close this window...')


if __name__ == '__main__':
    main()