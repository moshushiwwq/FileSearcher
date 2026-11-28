"""Application stylesheet: calm, compact and modern. Text only, no emoji."""

APP_STYLESHEET = """
* {
    font-family: "Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI";
    font-size: 13px;
    color: #1F2937;
}

QMainWindow, QWidget#CentralWidget, QScrollArea#ScrollPage, QWidget#TabPage {
    background: #F5F7FB;
}

QScrollArea#ScrollPage {
    border: none;
}

QMenuBar {
    background: transparent;
    border: none;
    padding: 0 2px;
}

QMenuBar::item {
    background: transparent;
    padding: 4px 9px;
    border-radius: 6px;
    color: #64748B;
}

QMenuBar::item:selected {
    background: #EAF1FF;
    color: #1D4ED8;
}

QMenu {
    background: #FFFFFF;
    border: 1px solid #E3E9F2;
    border-radius: 9px;
    padding: 6px;
}

QMenu::item {
    padding: 7px 28px 7px 13px;
    border-radius: 6px;
}

QMenu::item:selected {
    background: #EFF6FF;
    color: #1D4ED8;
}

QMenu::separator {
    height: 1px;
    background: #EEF2F8;
    margin: 5px 8px;
}

QLabel#AppMark {
    background: #2563EB;
    color: #FFFFFF;
    border-radius: 10px;
    font-size: 13px;
    font-weight: 700;
    letter-spacing: 1px;
}

QLabel#TitleLabel {
    font-size: 21px;
    font-weight: 700;
    color: #0F172A;
}

QLabel#SubtitleLabel {
    font-size: 12px;
    color: #7A879B;
}

QLabel#AuthorLabel {
    color: #94A3B8;
    font-size: 11px;
}

QLabel#DialogTitle {
    font-size: 15px;
    font-weight: 700;
    color: #0F172A;
}

QLabel#FieldLabel {
    color: #475569;
    font-weight: 600;
    min-width: 62px;
}

QLabel#HintLabel {
    color: #7C8A9E;
    font-size: 12px;
}

QLabel#PanelTitle {
    color: #0F172A;
    font-size: 14px;
    font-weight: 700;
}

QLabel#CountBadge {
    color: #1D4ED8;
    background: #EDF3FF;
    border: 1px solid #DCE7FD;
    border-radius: 9px;
    padding: 1px 8px;
    font-size: 11px;
}

QLabel#ComparisonLabel {
    color: #6B7A90;
    font-size: 12px;
}

QLabel#StatusLabel {
    color: #5B6B82;
    font-size: 12px;
}

QLabel#StatPillName {
    font-size: 11px;
    font-weight: 600;
}

QLabel#StatPillValue {
    font-size: 12px;
    font-weight: 700;
}

QFrame#StatPill {
    min-height: 22px;
    max-height: 22px;
}

QFrame#SearchCard, QFrame#Panel {
    background: #FFFFFF;
    border: 1px solid #E5EAF2;
    border-radius: 12px;
}

QFrame#NoticeBar {
    background: #EFF6FF;
    border: 1px solid #D7E6FD;
    border-radius: 9px;
}

QLabel#NoticeText {
    color: #1E40AF;
    font-size: 12px;
}

QPushButton#NoticeButton {
    min-height: 24px;
    padding: 0 10px;
    border-radius: 6px;
    border: 1px solid #BFDBFE;
    background: #FFFFFF;
    color: #1D4ED8;
    font-size: 12px;
}

QPushButton#NoticeButton:hover {
    background: #EFF6FF;
}

QToolButton#NoticeClose {
    border: none;
    background: transparent;
    color: #64748B;
    font-size: 15px;
    font-weight: 700;
    padding: 0 4px;
}

QToolButton#NoticeClose:hover {
    color: #1D4ED8;
}

QWidget#TabPage {
    background: transparent;
}

QTabWidget#MainTabs::pane {
    background: transparent;
    border: none;
    padding-top: 2px;
}

QTabWidget#MainTabs QTabBar::tab {
    background: transparent;
    color: #64748B;
    border: none;
    border-bottom: 2px solid transparent;
    padding: 8px 18px;
    margin-right: 2px;
    font-size: 13px;
}

QTabWidget#MainTabs QTabBar::tab:hover {
    color: #1D4ED8;
    background: #EDF3FF;
    border-top-left-radius: 8px;
    border-top-right-radius: 8px;
}

QTabWidget#MainTabs QTabBar::tab:selected {
    color: #1D4ED8;
    font-weight: 700;
    border-bottom: 2px solid #2563EB;
}

QLineEdit, QComboBox, QSpinBox {
    background: #FFFFFF;
    border: 1px solid #DCE3ED;
    border-radius: 8px;
    min-height: 34px;
    padding: 0 10px;
    selection-background-color: #BFDBFE;
    selection-color: #0F172A;
}

QLineEdit:hover, QComboBox:hover, QSpinBox:hover {
    border-color: #C3CFDF;
}

QLineEdit:focus, QComboBox:focus, QSpinBox:focus {
    border-color: #2563EB;
}

QLineEdit:read-only {
    background: #F8FAFC;
}

QLineEdit#FilterEdit, QComboBox#FilterCombo {
    min-height: 30px;
    border-radius: 8px;
    font-size: 12px;
}

QComboBox::drop-down {
    border: none;
    width: 24px;
}

QComboBox QAbstractItemView {
    background: #FFFFFF;
    border: 1px solid #E3E9F2;
    border-radius: 8px;
    selection-background-color: #EFF6FF;
    selection-color: #1D4ED8;
    outline: none;
    padding: 4px;
}

QCheckBox {
    color: #526176;
    spacing: 7px;
    font-size: 12px;
}

QPushButton {
    min-height: 32px;
    padding: 0 14px;
    background: #FFFFFF;
    border: 1px solid #DCE3ED;
    border-radius: 8px;
    color: #334155;
    font-size: 12px;
}

QPushButton:hover {
    background: #F8FAFC;
    border-color: #C3CFDF;
}

QPushButton:pressed {
    background: #F1F5F9;
}

QPushButton:disabled {
    color: #AAB6C6;
    background: #F8FAFC;
    border-color: #E9EEF5;
}

QPushButton#PrimaryButton {
    background: #2563EB;
    border: 1px solid #2563EB;
    color: #FFFFFF;
    font-weight: 600;
    padding: 0 18px;
}

QPushButton#PrimaryButton:hover {
    background: #1D4ED8;
    border-color: #1D4ED8;
}

QPushButton#PrimaryButton:pressed {
    background: #1E40AF;
    border-color: #1E40AF;
}

QPushButton#PrimaryButton:disabled {
    background: #BFDBFE;
    border-color: #BFDBFE;
    color: #EFF6FF;
}

QPushButton#StopButton {
    color: #B91C1C;
    border-color: #F6D5D5;
    background: #FFF8F8;
}

QPushButton#StopButton:hover {
    background: #FEE2E2;
    border-color: #FCA5A5;
}

QPushButton#DangerButton {
    color: #B91C1C;
    border-color: #F6D5D5;
    background: #FFF8F8;
}

QPushButton#DangerButton:hover {
    background: #FEE2E2;
    border-color: #FCA5A5;
}

QPushButton#DangerButton:disabled {
    color: #D6A5A5;
    background: #FFFBFB;
    border-color: #F8E3E3;
}

QPushButton#GhostButton {
    min-height: 30px;
    padding: 0 10px;
    background: transparent;
    border: 1px solid transparent;
    color: #64748B;
}

QPushButton#GhostButton:hover {
    background: #EFF3F9;
    border-color: #E2E8F0;
    color: #334155;
}

QToolButton#MoreButton {
    min-height: 30px;
    padding: 0 9px;
    background: transparent;
    border: 1px solid transparent;
    border-radius: 8px;
    color: #64748B;
    font-size: 12px;
}

QToolButton#MoreButton:hover {
    background: #EFF3F9;
    border-color: #E2E8F0;
}

QListWidget#HistoryList {
    background: transparent;
    border: none;
    outline: none;
    padding: 0;
}

QListWidget#HistoryList::item {
    background: #FFFFFF;
    border: 1px solid #E7EDF5;
    border-radius: 10px;
    padding: 8px 10px;
    margin-bottom: 6px;
    color: #334155;
}

QListWidget#HistoryList::item:hover {
    background: #F7FAFF;
    border-color: #D9E6FB;
}

QListWidget#HistoryList::item:selected {
    background: #EFF6FF;
    border-color: #BFDBFE;
    color: #1E3A8A;
}

QListWidget#HelpNav {
    background: #FFFFFF;
    border: none;
    border-right: 1px solid #E7EDF5;
    outline: none;
    padding: 10px 8px;
}

QListWidget#HelpNav::item {
    border-radius: 8px;
    padding: 8px 10px;
    margin-bottom: 2px;
    color: #526176;
}

QListWidget#HelpNav::item:hover {
    background: #F1F5FB;
}

QListWidget#HelpNav::item:selected {
    background: #EAF1FF;
    color: #1D4ED8;
    font-weight: 600;
}

QStackedWidget#HelpStack {
    background: #FFFFFF;
}

QLabel#HelpHeading {
    font-size: 18px;
    font-weight: 700;
    color: #0F172A;
    padding-bottom: 2px;
}

QLabel#HelpText {
    color: #4B5A70;
    font-size: 12px;
    line-height: 150%;
}

QFrame#AboutCard {
    background: #FFFFFF;
    border: 1px solid #E5EAF2;
    border-radius: 12px;
}

QLabel#AboutMark {
    background: #2563EB;
    color: #FFFFFF;
    border-radius: 15px;
    font-size: 17px;
    font-weight: 700;
    letter-spacing: 1px;
}

QLabel#AboutName {
    color: #0F172A;
    font-size: 20px;
    font-weight: 700;
}

QLabel#AboutVersion {
    color: #64748B;
    font-size: 11px;
}

QLabel#AboutDescription {
    color: #64748B;
    font-size: 12px;
}

QFrame#GithubCard {
    background: #0D1117;
    border: 1px solid #30363D;
    border-radius: 12px;
}

QLabel#GithubTitle {
    color: #F0F6FC;
    font-size: 16px;
    font-weight: 700;
    background: transparent;
}

QLabel#GithubUrl {
    color: #58A6FF;
    font-family: "Consolas", "Cascadia Mono", monospace;
    font-size: 12px;
    background: transparent;
}

QLabel#GithubHint {
    color: #8B949E;
    font-size: 11px;
    background: transparent;
}

QPushButton#GithubButton {
    background: #238636;
    border: 1px solid #2EA043;
    border-radius: 8px;
    color: #FFFFFF;
    font-weight: 600;
    padding: 0 14px;
}

QPushButton#GithubButton:hover {
    background: #2EA043;
    border-color: #3FB950;
}

QTableView, QTableWidget {
    background: #FFFFFF;
    alternate-background-color: #FAFBFD;
    border: 1px solid #E9EEF5;
    border-radius: 10px;
    outline: none;
    selection-background-color: #E8F0FE;
    selection-color: #0F172A;
    gridline-color: transparent;
}

QTableView::item {
    padding: 2px 8px;
}

QHeaderView::section {
    background: #F8FAFC;
    border: none;
    border-bottom: 1px solid #E8EDF4;
    padding: 7px 9px;
    color: #6B7A90;
    font-size: 11px;
    font-weight: 600;
}

QHeaderView::section:hover {
    background: #F1F5F9;
    color: #334155;
}

QTableCornerButton::section {
    background: #F8FAFC;
    border: none;
    border-bottom: 1px solid #E8EDF4;
}

QProgressBar {
    border: none;
    background: #E6EDF7;
    border-radius: 2px;
    max-height: 4px;
    min-height: 4px;
}

QProgressBar::chunk {
    background: #2563EB;
    border-radius: 2px;
}

QSplitter::handle {
    background: transparent;
}

QScrollBar:vertical {
    background: transparent;
    width: 9px;
    margin: 2px;
}

QScrollBar::handle:vertical {
    background: #D3DDEB;
    min-height: 28px;
    border-radius: 4px;
}

QScrollBar::handle:vertical:hover {
    background: #B9C7D9;
}

QScrollBar:horizontal {
    background: transparent;
    height: 9px;
    margin: 2px;
}

QScrollBar::handle:horizontal {
    background: #D3DDEB;
    min-width: 28px;
    border-radius: 4px;
}

QScrollBar::add-line, QScrollBar::sub-line {
    width: 0;
    height: 0;
}

QScrollBar::add-page, QScrollBar::sub-page {
    background: transparent;
}

QToolTip {
    background: #111827;
    color: #F8FAFC;
    border: none;
    border-radius: 6px;
    padding: 6px 8px;
    font-size: 12px;
}

QMessageBox, QDialog {
    background: #FFFFFF;
}
"""
