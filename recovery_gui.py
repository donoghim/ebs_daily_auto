import argparse
import importlib
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from datetime import datetime, timedelta
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from downloader_playwright import KST, parse_broadcast_date
from ebs_common import MANUAL_LOGIN_PROMPT, PROGRAMS


ROOT = Path(__file__).resolve().parent
read_missing_list = importlib.import_module('02_recover_missing').read_missing_list
SENSITIVE_ENV = (
    'GCP_CLIENT_ID', 'GCP_CLIENT_SECRET', 'GCP_REFRESH_TOKEN', 'GDRIVE_FOLDER_ID',
    'EBS_USERNAME', 'EBS_PASSWORD',
    'NOTION_TOKEN', 'NOTION_PARENT_PAGE_ID', 'GEMINI_API_KEY', 'OPENROUTER_API_KEY',
    'OPENAI_API_KEY', 'LESSON_API_KEY', 'LESSON_BASE_URL',
)


def parse_range(start_text, end_text):
    dates = []
    for text in (start_text.strip(), end_text.strip()):
        if text.isascii() and text.isdecimal() and len(text) in (6, 8):
            if len(text) == 6:
                text = '20' + text
            text = f'{text[:4]}-{text[4:6]}-{text[6:]}'
        try:
            dates.append(parse_broadcast_date(text))
        except argparse.ArgumentTypeError as exc:
            raise ValueError('유효한 시작일과 종료일을 입력하세요 (YYYY-MM-DD, YYYYMMDD, YYMMDD).') from exc
    start, end = dates
    if start > end:
        raise ValueError('종료일은 시작일보다 빠를 수 없습니다.')
    return start, end


def run_command(args, events):
    env = {**os.environ, 'PYTHONIOENCODING': 'utf-8'}
    secrets = sorted({env[name] for name in SENSITIVE_ENV if env.get(name)}, key=len, reverse=True)
    options = {'creationflags': subprocess.CREATE_NO_WINDOW} if sys.platform == 'win32' else {}
    try:
        with subprocess.Popen(
            [sys.executable, '-u', str(ROOT / args[0]), *args[1:]], cwd=ROOT, env=env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            encoding='utf-8', errors='replace', **options,
        ) as process:
            for line in process.stdout:
                if line.rstrip('\r\n') == MANUAL_LOGIN_PROMPT:
                    events.put(('login', process.stdin))
                else:
                    for secret in secrets:
                        line = line.replace(secret, '[숨김]')
                    events.put(('log', line))
            events.put(('exit', process.wait()))
    except OSError as exc:
        events.put(('error', str(exc)))


class RecoveryWindow:
    def __init__(self, root):
        self.root = root
        self.root.title('EBS 누락 방송 복구')
        self.root.geometry('800x750')
        self.root.minsize(630, 620)
        self.root.protocol('WM_DELETE_WINDOW', self.close)
        self.events = queue.Queue()
        self.busy = False
        self.new_csv = None
        self.csv_path = None
        self.audio_dir = tk.StringVar(value=str(ROOT / 'ebs-audio'))
        self.transcriber = tk.StringVar(value='gemini')
        self.csv_label = tk.StringVar(value='선택된 CSV 없음')
        self.status = tk.StringVar(value='기간을 입력하거나 기존 CSV를 여세요.')

        frame = ttk.Frame(root, padding=16)
        frame.pack(fill='both', expand=True)
        self.controls = []

        dates = ttk.LabelFrame(frame, text='1. Google Drive 누락 조회', padding=8)
        dates.pack(fill='x')
        ttk.Label(dates, text='시작일 (KST)').grid(row=0, column=0, sticky='w')
        ttk.Label(dates, text='종료일 (KST)').grid(row=0, column=2, sticky='w')
        self.start_date = ttk.Entry(dates, width=13)
        self.end_date = ttk.Entry(dates, width=13)
        self.start_date.grid(row=0, column=1, padx=(4, 10))
        self.end_date.grid(row=0, column=3, padx=(4, 10))
        self.controls.extend((self.start_date, self.end_date))
        self.button(dates, '최근 7일', self.recent_dates).grid(row=0, column=4, padx=(0, 4))
        self.button(dates, '조회 및 CSV 저장', self.scan).grid(row=0, column=5)
        ttk.Label(dates, text='양끝 포함 · 일요일 제외 · YYYY-MM-DD / YYYYMMDD / YYMMDD').grid(
            row=1, column=0, columnspan=6, sticky='w', pady=(5, 0)
        )

        preview = ttk.LabelFrame(frame, text='2. 복구 대상 확인', padding=8)
        preview.pack(fill='both', expand=True, pady=8)
        self.button(preview, '기존 CSV 열기', self.open_csv).pack(anchor='w')
        ttk.Entry(preview, textvariable=self.csv_label, state='readonly').pack(fill='x', pady=4)
        self.preview = self.text_area(preview, height=6)

        recover = ttk.LabelFrame(frame, text='3. 복구 실행', padding=8)
        recover.pack(fill='x')
        folder = ttk.Frame(recover)
        folder.pack(fill='x')
        ttk.Label(folder, text='저장 폴더').pack(side='left')
        ttk.Entry(folder, textvariable=self.audio_dir, state='readonly').pack(
            side='left', fill='x', expand=True, padx=6
        )
        self.button(folder, '찾아보기', self.choose_folder).pack(side='right')
        actions = ttk.Frame(recover)
        actions.pack(fill='x', pady=(6, 0))
        self.download = self.button(actions, '로컬 다운로드', lambda: self.recover(False))
        self.upload = self.button(actions, '다운로드 + Drive 업로드', lambda: self.recover(True))
        self.download.pack(side='left', padx=(0, 6))
        self.upload.pack(side='left')
        self.recovery_programs = self.program_checks(recover, '복구 후 Notion 교재 등록')

        notion = ttk.LabelFrame(frame, text='4. 노션 교재 등록', padding=8)
        notion.pack(fill='x', pady=(8, 0))
        self.local_programs = self.program_checks(notion, '위 기간과 저장 폴더의 로컬 녹음')
        transcriber_row = ttk.Frame(notion)
        transcriber_row.pack(fill='x', pady=(8, 0))
        ttk.Label(transcriber_row, text='전사 방식 (3·4번 공통)').pack(side='left', padx=(0, 8))
        self.transcriber_buttons = {}
        for method, label in (('gemini', 'Gemini API'), ('whisper', '로컬 Whisper')):
            option = tk.Radiobutton(
                transcriber_row, text=label, value=method, variable=self.transcriber,
                indicatoron=False, width=13, padx=10, pady=5, borderwidth=0, relief='flat',
                highlightthickness=2, highlightcolor='#77a7ef',
                command=self.update_transcriber_selection,
            )
            option.pack(side='left', padx=(0, 4))
            self.transcriber_buttons[method] = option
        self.update_transcriber_selection()
        self.button(notion, '선택한 방송 교재 등록', self.publish_local).pack(anchor='w', pady=(8, 0))

        log = ttk.LabelFrame(frame, text='진행 로그', padding=8)
        log.pack(fill='both', expand=True, pady=(8, 0))
        self.log = self.text_area(log, height=7)
        ttk.Label(frame, textvariable=self.status, wraplength=590).pack(anchor='w', pady=(6, 0))
        self.set_busy(False)

    def button(self, parent, label, command):
        button = ttk.Button(parent, text=label, command=command)
        self.controls.append(button)
        return button

    def program_checks(self, parent, label):
        row = ttk.Frame(parent)
        row.pack(fill='x', pady=(6, 0))
        ttk.Label(row, text=label).pack(side='left', padx=(0, 8))
        variables = {}
        for program, (time, _) in PROGRAMS.items():
            variable = tk.BooleanVar(value=False)
            check = ttk.Checkbutton(row, text=f'{program}({time[:2]}:{time[2:4]})', variable=variable)
            check.pack(side='left', padx=(0, 8))
            self.controls.append(check)
            variables[program] = variable
        return variables

    def update_transcriber_selection(self):
        selected_method = self.transcriber.get()
        for method, button in self.transcriber_buttons.items():
            selected = method == selected_method
            background = '#174c96' if selected else '#e9eef6'
            foreground = '#ffffff' if selected else '#24364c'
            button.configure(
                background=background, selectcolor=background, foreground=foreground,
                activebackground='#123d7a' if selected else '#dbe6f7', activeforeground=foreground,
                disabledforeground='#dce9ff' if selected else '#627188',
                highlightbackground=background,
            )

    def notion_args(self, variables):
        args = [arg for program, variable in variables.items() if variable.get()
                for arg in ('--notion-program', program)]
        if args:
            args.extend(('--transcriber', self.transcriber.get()))
        return args

    @staticmethod
    def text_area(parent, height):
        area = ttk.Frame(parent)
        area.pack(fill='both', expand=True)
        scrollbar = ttk.Scrollbar(area)
        scrollbar.pack(side='right', fill='y')
        text = tk.Text(area, height=height, width=1, wrap='word', state='disabled',
                       yscrollcommand=scrollbar.set)
        text.pack(side='left', fill='both', expand=True)
        scrollbar.configure(command=text.yview)
        return text

    @staticmethod
    def write(widget, text, clear=False):
        widget.configure(state='normal')
        if clear:
            widget.delete('1.0', 'end')
        widget.insert('end', text)
        if not clear:
            widget.see('end')
        widget.configure(state='disabled')

    def recent_dates(self):
        yesterday = datetime.now(KST).date() - timedelta(days=1)
        for field, date in ((self.start_date, yesterday - timedelta(days=6)), (self.end_date, yesterday)):
            field.delete(0, 'end')
            field.insert(0, date.isoformat())

    def scan(self):
        try:
            start, end = parse_range(self.start_date.get(), self.end_date.get())
        except ValueError as exc:
            messagebox.showerror('날짜 확인', str(exc), parent=self.root)
            return
        path = filedialog.asksaveasfilename(
            parent=self.root, title='새 누락 목록 CSV 저장', initialdir=ROOT,
            initialfile=f'missing_{start:%Y%m%d}_{end:%Y%m%d}.csv',
            defaultextension='.csv', filetypes=[('CSV', '*.csv')], confirmoverwrite=False,
        )
        if not path:
            return
        if Path(path).exists():
            messagebox.showerror('CSV 저장', '기존 CSV를 덮어쓰지 않습니다. 새 이름을 선택하세요.', parent=self.root)
            return
        self.show_csv(None)
        self.new_csv = Path(path)
        self.start(['01_create_missing_list.py', '--start', start.isoformat(),
                    '--end', end.isoformat(), '--output', path], 'Drive에서 누락 방송을 조회하는 중…')

    def open_csv(self):
        path = filedialog.askopenfilename(parent=self.root, initialdir=ROOT, filetypes=[('CSV', '*.csv')])
        if path:
            self.show_csv(Path(path))

    def show_csv(self, path):
        self.csv_path = None
        self.csv_label.set(str(path) if path else '선택된 CSV 없음')
        self.write(self.preview, '', clear=True)
        if path:
            try:
                rows = read_missing_list(path)
            except (OSError, ValueError) as exc:
                self.status.set('CSV를 읽지 못했습니다.')
                messagebox.showerror('CSV 확인', str(exc), parent=self.root)
            else:
                self.csv_path = path if rows else None
                self.write(self.preview, '\n'.join(row['filename'] for row in rows), clear=True)
                self.status.set(f'복구 대상 {len(rows)}건' if rows else '누락 항목이 없습니다 (0건).')
        self.set_busy(self.busy)

    def choose_folder(self):
        path = filedialog.askdirectory(parent=self.root, initialdir=ROOT)
        if path:
            self.audio_dir.set(path)

    def recover(self, upload):
        if upload and not messagebox.askyesno(
            'Drive 업로드 확인', '복구한 파일을 .env에 설정된 Google Drive 폴더에도 업로드합니다. 계속할까요?',
            parent=self.root,
        ):
            return
        args = ['02_recover_missing.py', str(self.csv_path), '--output', self.audio_dir.get()]
        if upload:
            args.append('--upload')
        tasks = ['로컬 복구']
        if upload:
            tasks.append('Drive 업로드')
        notion_args = self.notion_args(self.recovery_programs)
        if notion_args:
            args.extend(notion_args)
            tasks.append('Notion 교재 등록')
        self.start(args, ' · '.join(tasks) + ' 중…')

    def publish_local(self):
        notion_args = self.notion_args(self.local_programs)
        if not notion_args:
            messagebox.showerror('노션 교재 등록', '등록할 방송을 선택하세요.', parent=self.root)
            return
        try:
            start, end = parse_range(self.start_date.get(), self.end_date.get())
            if end > datetime.now(KST).date():
                raise ValueError('종료일은 오늘 이후일 수 없습니다.')
        except ValueError as exc:
            messagebox.showerror('날짜 확인', str(exc), parent=self.root)
            return
        args = ['02_recover_missing.py', '--output', self.audio_dir.get(),
                '--start', start.isoformat(), '--end', end.isoformat(), *notion_args]
        self.start(args, '로컬 녹음으로 Notion 교재 등록 중…')

    def set_busy(self, busy):
        self.busy = busy
        for widget in self.controls:
            widget.state(['disabled'] if busy else ['!disabled'])
        for option in self.transcriber_buttons.values():
            option.configure(state='disabled' if busy else 'normal')
        if not self.csv_path:
            self.download.state(['disabled'])
            self.upload.state(['disabled'])

    def start(self, args, status):
        self.set_busy(True)
        self.write(self.log, '', clear=True)
        self.status.set(status)
        threading.Thread(target=run_command, args=(args, self.events)).start()
        self.root.after(50, self.poll)

    def poll(self):
        try:
            while True:
                kind, value = self.events.get_nowait()
                if kind == 'log':
                    self.write(self.log, value)
                elif kind == 'login':
                    self.confirm_login(value)
                else:
                    csv_path, self.new_csv = self.new_csv, None
                    self.set_busy(False)
                    if kind == 'error':
                        self.write(self.log, f'{value}\n')
                        self.status.set('작업을 실행할 수 없습니다. 진행 로그를 확인하세요.')
                    elif value != 0:
                        self.status.set(f'작업이 완료되지 않았습니다 (종료 코드 {value}). 진행 로그를 확인하세요.')
                    elif csv_path:
                        self.show_csv(csv_path)
                    else:
                        self.status.set('작업 완료. 성공 건수와 검증 결과는 진행 로그에 표시됩니다.')
                    return
        except queue.Empty:
            self.root.after(50, self.poll)

    def confirm_login(self, stream):
        confirmed = messagebox.askokcancel(
            'EBS 로그인 대기', '열린 브라우저에서 EBS 로그인을 마친 뒤 확인을 누르세요.\n'
            '로그인할 수 없으면 취소를 누르세요.', parent=self.root,
        )
        try:
            with stream:
                if confirmed:
                    stream.write('\n')
        except (OSError, ValueError) as exc:
            self.write(self.log, f'EBS 로그인 응답을 전달하지 못했습니다: {exc}\n')

    def close(self):
        if self.busy:
            messagebox.showinfo('작업 진행 중', '작업이 끝난 뒤 창을 닫을 수 있습니다.', parent=self.root)
        else:
            self.root.destroy()


if __name__ == '__main__':
    root = tk.Tk()
    RecoveryWindow(root)
    root.mainloop()
