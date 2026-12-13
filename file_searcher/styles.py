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

/* 说明性文字（QSS 里仍保留规则，界面上的实例已被统一移除）；后面几个
   是功能性状态文字，沿用同样的浅灰小字样式。 */
QLabel#HintLabel,
QLabel#RunStatus,
QLabel#CopyCounters,
QLabel#CopyFileCounters,
QLabel#CopyCurrent,
QLabel#CopySpeed,
QLabel#ScheduleStatus,
QLabel#QuietStatus {
    color: #7C8A9E;
    font-size: 12px;
}

QLabel#PanelTitle,
QLabel#RunTitle {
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

QLabel#RunTag {
    color: #B45309;
    background: #FFFBEB;
    border: 1px solid #FDE68A;
    border-radius: 9px;
    padding: 1px 8px;
    font-size: 11px;
    font-weight: 600;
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

QTabWidget#MainTabs::pane,
QTabWidget#ScheduleTabs::pane {
    background: transparent;
    border: none;
    padding-top: 2px;
}

QTabWidget#MainTabs QTabBar::tab,
QTabWidget#ScheduleTabs QTabBar::tab {
    background: transparent;
    color: #64748B;
    border: none;
    border-bottom: 2px solid transparent;
    padding: 8px 18px;
    margin-right: 2px;
    font-size: 13px;
}

QTabWidget#MainTabs QTabBar::tab:hover,
QTabWidget#ScheduleTabs QTabBar::tab:hover {
    color: #1D4ED8;
    background: #EDF3FF;
    border-top-left-radius: 8px;
    border-top-right-radius: 8px;
}

QTabWidget#MainTabs QTabBar::tab:selected,
QTabWidget#ScheduleTabs QTabBar::tab:selected {
    color: #1D4ED8;
    font-weight: 700;
    border-bottom: 2px solid #2563EB;
}

QTabWidget#ScheduleTabs QTabBar::tab {
    padding: 6px 16px;
    font-size: 12px;
}

/* 搜索结果 / 复制结果里的任务标签页：每个任务一个，可关闭。 */
QTabWidget#RunTabs::pane {
    background: transparent;
    border: none;
    border-top: 1px solid #E3E9F2;
    padding-top: 6px;
}

QTabWidget#RunTabs QTabBar::tab {
    /* 底色由 _RunTabBar 自绘（运行中淡绿 / 停止浅红 / 结束白色），
       这里必须是透明的，否则会把状态色盖住。 */
    background: transparent;
    color: #4B5A70;
    border: 1px solid #E3E9F2;
    border-bottom: none;
    border-top-left-radius: 9px;
    border-top-right-radius: 9px;
    padding: 6px 10px 6px 14px;
    margin-right: 4px;
    margin-top: 3px;
    font-size: 12px;
}

QTabWidget#RunTabs QTabBar::tab:hover {
    color: #1D4ED8;
    border-color: #C7DAFB;
}

QTabWidget#RunTabs QTabBar::tab:selected {
    background: transparent;
    color: #1D4ED8;
    border-color: #BFDBFE;
    font-weight: 600;
}

QTabWidget#RunTabs QTabBar {
    background: transparent;
}

/* 关闭按钮：QToolButton 带标准“叉”图标；qss 的 close-button 规则只留背景。 */
QTabBar::close-button {
    background: transparent;
    border-radius: 6px;
}

QToolButton#TabCloseButton {
    background: transparent;
    border: none;
    border-radius: 6px;
    padding: 1px;
    margin-left: 6px;
}

QToolButton#TabCloseButton:hover {
    background: #DCE7FD;
}

QPushButton#TabToolButton {
    min-height: 22px;
    padding: 0 8px;
    background: #FFFFFF;
    border: 1px solid #E3E9F2;
    border-radius: 7px;
    color: #64748B;
    font-size: 11px;
}

QPushButton#TabToolButton:hover {
    border-color: #C7DAFB;
    color: #1D4ED8;
}

QPushButton#TabToolButton:disabled {
    color: #B4BECD;
    border-color: #EDF1F7;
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

QComboBox#FilterCombo {
    padding-right: 6px;
}

QComboBox#FilterComboLarge, QComboBox#FilterComboSmall {
    min-height: 30px;
    border-radius: 8px;
    font-size: 12px;
    padding-right: 6px;
}

QComboBox#FilterComboLarge {
    min-width: 132px;
}

QComboBox#FilterComboSmall {
    min-width: 62px;
    max-width: 84px;
}

QSpinBox#FilterSpin {
    min-height: 30px;
    border-radius: 8px;
    font-size: 12px;
    min-width: 76px;
    max-width: 112px;
    padding-right: 6px;
}

QDateTimeEdit#FilterDate {
    min-height: 30px;
    border-radius: 8px;
    font-size: 12px;
    min-width: 136px;
    padding-right: 6px;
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

QDateTimeEdit, QTimeEdit {
    background: #FFFFFF;
    border: 1px solid #DCE3ED;
    border-radius: 8px;
    min-height: 34px;
    padding: 0 8px;
}

QDateTimeEdit:hover, QTimeEdit:hover {
    border-color: #C3CFDF;
}

QDateTimeEdit:focus, QTimeEdit:focus {
    border-color: #2563EB;
}

QSpinBox::up-button, QSpinBox::down-button,
QDateTimeEdit::up-button, QDateTimeEdit::down-button,
QTimeEdit::up-button, QTimeEdit::down-button {
    width: 16px;
    border: none;
    background: transparent;
}

QSpinBox::up-button:hover, QSpinBox::down-button:hover,
QDateTimeEdit::up-button:hover, QDateTimeEdit::down-button:hover,
QTimeEdit::up-button:hover, QTimeEdit::down-button:hover {
    background: #EFF3F9;
    border-radius: 4px;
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

QPushButton#SegmentedButton {
    min-height: 30px;
    padding: 0 14px;
    margin-right: 2px;
    background: transparent;
    border: 1px solid transparent;
    border-radius: 8px;
    color: #64748B;
    font-size: 12px;
}

QPushButton#SegmentedButton:hover {
    background: #EFF3F9;
    border-color: #E2E8F0;
    color: #334155;
}

QPushButton#SegmentedButton:checked {
    background: #EAF1FF;
    border-color: #BFDBFE;
    color: #1D4ED8;
    font-weight: 600;
}

QToolButton#CategoryToggle {
    min-height: 30px;
    padding: 0 10px;
    background: transparent;
    border: 1px solid transparent;
    border-radius: 8px;
    color: #64748B;
    font-size: 12px;
}

QToolButton#CategoryToggle:hover {
    background: #EFF3F9;
    border-color: #E2E8F0;
    color: #334155;
}

QToolButton#CategoryToggle:checked {
    background: #EAF1FF;
    border-color: #BFDBFE;
    color: #1D4ED8;
}

QToolButton#CardToggle {
    border: none;
    background: transparent;
    color: #64748B;
    font-size: 12px;
    padding: 2px 6px;
}

/* 筛选按钮：整套筛选控件收进弹层，页面上只占一个按钮。 */
QToolButton#FilterMenuButton {
    min-height: 30px;
    padding: 0 12px;
    background: #FFFFFF;
    border: 1px solid #E3E9F2;
    border-radius: 8px;
    color: #475569;
    font-size: 12px;
}

QToolButton#FilterMenuButton:hover {
    border-color: #C7DAFB;
    color: #1D4ED8;
}

QToolButton#FilterMenuButton[active="true"] {
    background: #EAF1FF;
    border-color: #BFDBFE;
    color: #1D4ED8;
    font-weight: 600;
}

QWidget#FilterPopup {
    background: #FFFFFF;
    border: 1px solid #DCE3ED;
    border-radius: 10px;
}

QToolButton#CardToggle:hover {
    color: #1D4ED8;
}

QToolButton#CardToggle:checked {
    color: #1D4ED8;
}

QFrame#CardHeader {
    background: transparent;
    border: none;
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

QTreeWidget#HistoryTree {
    background: transparent;
    border: none;
    outline: none;
    padding: 0;
}

QTreeWidget#HistoryTree::item {
    background: #FFFFFF;
    border: 1px solid #E7EDF5;
    border-radius: 10px;
    padding: 7px 10px;
    margin-bottom: 6px;
    color: #334155;
}

QTreeWidget#HistoryTree::item:hover {
    background: #F7FAFF;
    border-color: #D9E6FB;
}

QTreeWidget#HistoryTree::item:selected {
    background: #EFF6FF;
    border-color: #BFDBFE;
    color: #1E3A8A;
}

QTreeWidget#HistoryTree::branch {
    background: transparent;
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

/* 复制任务的进度条要看得清：覆盖上面的“细线”默认样式（min/max-height
   必须显式写回，否则会被 4px 的默认值压扁）。圆角取高度的一半，
   整条进度看起来是圆头的胶囊，而不是方角矩形。 */
QProgressBar#CopyProgress {
    border: 1px solid #DDE7FB;
    background: #EEF3FF;
    min-height: 20px;
    max-height: 20px;
    border-radius: 10px;
}

QProgressBar#CopyFileProgress {
    border: 1px solid #E3EAF6;
    background: #F2F6FF;
    min-height: 18px;
    max-height: 18px;
    border-radius: 9px;
}

QProgressBar::chunk {
    background: #2563EB;
    border-radius: 2px;
}

/* 圆角进度条里的填充块同样收成圆头，两端才不会露出方角。 */
QProgressBar#CopyProgress::chunk {
    border-radius: 9px;
}

QProgressBar#CopyFileProgress::chunk {
    border-radius: 8px;
}

/* 列表 / 表格：至少 400px 高；名称列完整显示（不省略、必要时换行）。 */
QTableView, QTableWidget, QTreeWidget, QListWidget {
    min-height: 400px;
    show-decoration-selected: 0;
}

QSplitter::handle {
    background: transparent;
}

/* 滚动条：在原 9px 基础上加粗到 3 倍（27px），更好点、也更容易看清位置。 */
QScrollBar:vertical {
    background: transparent;
    width: 27px;
    margin: 2px;
}

QScrollBar::handle:vertical {
    background: #D3DDEB;
    min-height: 84px;
    border-radius: 12px;
}

QScrollBar::handle:vertical:hover {
    background: #B9C7D9;
}

QScrollBar:horizontal {
    background: transparent;
    height: 27px;
    margin: 2px;
}

QScrollBar::handle:horizontal {
    background: #D3DDEB;
    min-width: 84px;
    border-radius: 12px;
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

/* ---- File copy / organizer (palette imported from the copy tool) ---- */

QFrame#CopyCard, QFrame#CopyProgressCard {
    background: #FFFFFF;
    border: 1px solid #E5EAF2;
    border-radius: 12px;
}

QFrame#CopyProgressCard {
    background: #F8FAFF;
    border-color: #DDE7FB;
}

QLabel#CopyPhaseLabel {
    color: #3B5BDB;
    font-size: 13px;
    font-weight: 700;
}

QPushButton#CopyPrimary {
    background: #5C7CFA;
    border: 1px solid #5C7CFA;
    color: #FFFFFF;
    font-weight: 600;
    padding: 0 20px;
}

QPushButton#CopyPrimary:hover {
    background: #748FFC;
    border-color: #748FFC;
}

QPushButton#CopyPrimary:pressed {
    background: #4C6EF5;
    border-color: #4C6EF5;
}

QPushButton#CopyPrimary:disabled {
    background: #C5D3FE;
    border-color: #C5D3FE;
    color: #F4F7FF;
}

/* 复制页固定在顶部的进度区：不随日志表滚动。 */
QWidget#PageFixedHeader {
    background: transparent;
}

QTableWidget#CopyLogTable, QTableWidget#CopyHistoryTable,
QTableWidget#CopyTaskTable {
    border: none;
    background: #FFFFFF;
    alternate-background-color: #F8FAFF;
    selection-background-color: #EDF3FF;
    selection-color: #1E3A8A;
}
"""
