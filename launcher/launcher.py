import tkinter as tk
from tkinter import messagebox
from tkinter.scrolledtext import ScrolledText
import subprocess
import threading
import webbrowser
import os
import sys
import shutil

# Change to the parent directory where docker-compose.yml is located
if getattr(sys, 'frozen', False):
    # If the application is run as a bundle, the PyInstaller bootloader
    # extends the sys module by a flag frozen=True and sets the app
    # path into variable _MEIPASS'.
    application_path = os.path.dirname(sys.executable)
else:
    application_path = os.path.dirname(os.path.abspath(__file__))

PROJECT_DIR = os.path.dirname(application_path)
os.chdir(PROJECT_DIR)

def docker_compose_command(*args):
    if shutil.which("docker"):
        return ["docker", "compose", *args]
    return ["docker-compose", *args]

class CamAILauncher(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("CamAI Server Manager")
        self.geometry("600x450")
        self.resizable(False, False)

        # Configure grid
        self.grid_columnconfigure(0, weight=1)

        # Title Label
        title_label = tk.Label(self, text="CamAI System Control", font=("Helvetica", 16, "bold"))
        title_label.grid(row=0, column=0, pady=10)

        # Status Label
        self.status_label = tk.Label(self, text="Checking Docker status...", fg="blue", font=("Helvetica", 10))
        self.status_label.grid(row=1, column=0, pady=5)

        # Buttons Frame
        btn_frame = tk.Frame(self)
        btn_frame.grid(row=2, column=0, pady=10)

        self.btn_start = tk.Button(btn_frame, text="▶ Khởi động (Start)", bg="#4CAF50", fg="white",
                                   font=("Helvetica", 11, "bold"), width=18, command=self.start_server)
        self.btn_start.grid(row=0, column=0, padx=5)

        self.btn_stop = tk.Button(btn_frame, text="⏹ Dừng lại (Stop)", bg="#f44336", fg="white",
                                  font=("Helvetica", 11, "bold"), width=18, command=self.stop_server)
        self.btn_stop.grid(row=0, column=1, padx=5)

        self.btn_web = tk.Button(btn_frame, text="🌐 Mở Giao diện Web", bg="#2196F3", fg="white",
                                 font=("Helvetica", 11, "bold"), width=18, command=self.open_web)
        self.btn_web.grid(row=0, column=2, padx=5)

        # Log Area
        log_label = tk.Label(self, text="System Logs:")
        log_label.grid(row=3, column=0, sticky="w", padx=20)

        self.log_area = ScrolledText(self, wrap=tk.WORD, width=70, height=15, bg="#f5f5f5")
        self.log_area.grid(row=4, column=0, padx=20, pady=5)

        # Initial Check
        self.check_docker_thread()

    def log(self, message):
        self.log_area.insert(tk.END, message + "\n")
        self.log_area.see(tk.END)

    def set_buttons_state(self, state):
        self.btn_start.config(state=state)
        self.btn_stop.config(state=state)

    def run_command(self, cmd, success_msg, error_msg):
        self.set_buttons_state(tk.DISABLED)
        try:
            # Use CREATE_NO_WINDOW to hide the console window when running from pythonw/exe
            creationflags = 0
            if sys.platform == "win32":
                creationflags = subprocess.CREATE_NO_WINDOW

            process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                       text=True, creationflags=creationflags, cwd=PROJECT_DIR)

            for line in process.stdout:
                self.after(0, self.log, line.strip())

            process.wait()
            if process.returncode == 0:
                self.after(0, self.log, success_msg)
            else:
                self.after(0, self.log, f"{error_msg} (Exit code: {process.returncode})")
        except Exception as e:
            self.after(0, self.log, f"Lỗi thực thi lệnh: {str(e)}")
        finally:
            self.after(0, self.set_buttons_state, tk.NORMAL)

    def check_docker_thread(self):
        threading.Thread(target=self.check_docker, daemon=True).start()

    def check_docker(self):
        try:
            creationflags = 0
            if sys.platform == "win32":
                creationflags = subprocess.CREATE_NO_WINDOW
            result = subprocess.run(["docker", "info"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=creationflags)
            if result.returncode == 0:
                self.after(0, self.status_label.config, {"text": "Docker is running ✅", "fg": "green"})
                self.after(0, self.log, "Docker đã sẵn sàng.")
            else:
                self.after(0, self.status_label.config, {"text": "Docker is NOT running ❌", "fg": "red"})
                self.after(0, self.log, "Vui lòng bật Docker Desktop trước khi chạy server.")
        except FileNotFoundError:
            self.after(0, self.status_label.config, {"text": "Docker not found ❌", "fg": "red"})
            self.after(0, self.log, "Không tìm thấy Docker. Vui lòng cài đặt Docker Desktop.")

    def start_server(self):
        self.log("Đang khởi động server (có thể mất vài phút nếu build lại lần đầu)...")
        cmd = docker_compose_command("up", "-d", "--build")
        threading.Thread(target=self.run_command, args=(cmd, "✅ Server đã chạy thành công!", "❌ Lỗi khi khởi động server."), daemon=True).start()

    def stop_server(self):
        self.log("Đang dừng server...")
        cmd = docker_compose_command("down")
        threading.Thread(target=self.run_command, args=(cmd, "✅ Đã dừng server.", "❌ Lỗi khi dừng server."), daemon=True).start()

    def open_web(self):
        self.log("Mở trình duyệt web: http://127.0.0.1:8124")
        webbrowser.open("http://127.0.0.1:8124")

if __name__ == "__main__":
    app = CamAILauncher()
    app.mainloop()
